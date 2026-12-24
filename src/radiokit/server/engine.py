"""The engine: sole owner and consumer of the sample source.

One thread pulls blocks from the source and offers each to the workers' bounded queues.
Requests from browsers arrive as commands that run on that same thread *between* blocks, so
nothing else ever touches the source and a block never straddles a settings change made here.

The engine does no DSP and never waits for a worker, a browser or the event loop, so the only
thing that can delay reading the source is the source itself.
"""

from __future__ import annotations

import contextlib
import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Generator
from concurrent.futures import Future
from typing import Any, Protocol

from radiokit.device import LibrtlsdrUnavailableError
from radiokit.dsp.types import ComplexArray
from radiokit.server.config import (
    SourceConfig,
    SpectrumSettings,
    block_size_for,
    build_source,
    check_center_freq,
)
from radiokit.server.spectrum import RowMaker
from radiokit.server.workers import BlockWorker, IqBlock
from radiokit.sources.base import SampleSource, TunableSource

__all__ = ["Engine", "EngineError", "EngineListener"]

log = logging.getLogger(__name__)

_STATS_INTERVAL_S = 0.5
#: Commands waiting for the engine; more than this means it is stuck.
_MAX_COMMANDS = 64
#: Spectrum backlog before old blocks are skipped (~0.45 s at 14 ms per block).
_SPECTRUM_QUEUE = 32


class EngineListener(Protocol):
    """Receives engine output. Called from engine threads; must return quickly."""

    def on_row(self, seq: int, frame: bytes) -> None: ...

    def on_state(self, state: dict[str, Any]) -> None: ...

    def on_stats(self, stats: dict[str, Any]) -> None: ...


class EngineError(Exception):
    """A failure to show to the user, with a stable ``code`` for the browser."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _explain_open_failure(exc: Exception) -> EngineError:
    """Map what opening a dongle can raise to a code the browser has advice for."""
    if isinstance(exc, LibrtlsdrUnavailableError):
        return EngineError("no_driver", str(exc))
    errno = getattr(exc.__cause__, "errno", None)  # libusb code, see device.open_rtlsdr
    code = {-3: "no_permission", -6: "device_busy", -4: "device_lost"}.get(errno or 0)
    if code is None:
        code = "no_device" if "no RTL-SDR found" in str(exc) else "open_failed"
    return EngineError(code, str(exc))


class Engine:
    """Runs a source and its workers.

    Args:
        listener: Where rows, state changes and statistics go.
        source_factory: Builds a source from its configuration (a hook for tests).
        config: Source settings to offer initially; nothing is opened until :meth:`start`.
    """

    def __init__(
        self,
        listener: EngineListener,
        source_factory: Callable[[SourceConfig], SampleSource] = build_source,
        config: SourceConfig | None = None,
    ) -> None:
        self._listener = listener
        self._factory = source_factory
        self._commands: queue.Queue[tuple[Callable[[], None], Future[None]]] = queue.Queue(
            _MAX_COMMANDS
        )
        self._closing = False
        self._thread = threading.Thread(target=self._run, name="radiokit-engine", daemon=True)

        # Everything below is only touched by the engine thread.
        self._config = config or SourceConfig(kind="simulated", center_freq=100.1e6)
        self._source: SampleSource | None = None
        self._stream: Generator[ComplexArray, None, None] | None = None
        self._error: EngineError | None = None
        self._epoch = 0
        self._started_at = 0.0
        self._next_stats = 0.0
        self._row_marks: deque[tuple[float, int]] = deque(maxlen=6)

        self._rows = RowMaker(SpectrumSettings())
        self._spectrum = BlockWorker("spectrum", self._make_rows, _SPECTRUM_QUEUE)

    # -- lifecycle (any thread) ----------------------------------------------------------------
    def launch(self) -> None:
        """Start the engine's threads (idle until :meth:`start`)."""
        self._spectrum.start()
        self._thread.start()

    def close(self, timeout: float = 8.0) -> None:
        """Close the source and end all threads. Safe to call twice."""
        self._closing = True
        if self._thread.is_alive():
            with contextlib.suppress(queue.Full):  # full: it sees _closing while draining
                self._commands.put_nowait((lambda: None, Future()))  # wake it if idle
            self._thread.join(timeout)
            if self._thread.is_alive():
                log.warning("engine did not stop within %g s", timeout)
        self._spectrum.stop()

    # -- commands (any thread) -----------------------------------------------------------------
    def _submit(self, fn: Callable[[], None]) -> Future[None]:
        done: Future[None] = Future()
        if self._closing:
            done.set_exception(EngineError("closing", "the server is shutting down"))
            return done
        try:
            self._commands.put_nowait((fn, done))
        except queue.Full:
            done.set_exception(EngineError("busy", "the radio is not responding"))
        return done

    def start(self, config: SourceConfig) -> Future[None]:
        """Open ``config`` (replacing the current source). Fails with :class:`EngineError`."""
        return self._submit(lambda: self._start(config))

    def stop(self) -> Future[None]:
        """Close the source."""
        return self._submit(self._stop)

    def tune(self, center_freq: float) -> Future[None]:
        """Move the hardware center frequency (while stopped: the one to start at)."""
        return self._submit(lambda: self._tune(center_freq))

    def set_spectrum(self, settings: SpectrumSettings) -> Future[None]:
        """Change FFT size and row rate."""
        return self._submit(lambda: self._set_spectrum(settings))

    # -- engine thread -------------------------------------------------------------------------
    def _run(self) -> None:
        self._publish_state()
        try:
            while not self._closing:
                self._run_commands()
                if self._stream is not None:
                    self._pump(self._stream)
        finally:
            self._release()
            while not self._commands.empty():
                self._commands.get_nowait()[1].cancel()

    def _run_commands(self) -> None:
        """Run queued commands; when idle, wait for one."""
        while not self._closing:
            try:
                fn, done = self._commands.get(block=self._stream is None)
            except queue.Empty:
                return
            if not done.set_running_or_notify_cancel():
                continue
            try:
                fn()
            except Exception as exc:
                if not isinstance(exc, EngineError):
                    log.exception("command failed")
                done.set_exception(exc)
            else:
                done.set_result(None)

    def _pump(self, stream: Generator[ComplexArray, None, None]) -> None:
        """Move one block from the source to the workers."""
        source = self._source
        assert source is not None
        try:
            samples = next(stream)
        except StopIteration:
            # A dongle whose USB read ends without an error was unplugged; live sources never
            # just finish.
            self._fail(EngineError("device_lost", "the radio stopped sending samples"))
            return
        except Exception as exc:
            log.warning("source failed: %s", exc)
            self._fail(EngineError("device_lost", str(exc)))
            return
        samples.flags.writeable = False  # shared between workers
        stats = source.stats
        self._spectrum.offer(
            IqBlock(
                samples=samples,
                sample_index=stats.samples_delivered - samples.size + stats.dropped_samples,
                center_freq=source.block_center_freq,
                sample_rate=source.sample_rate,
                epoch=self._epoch,
            )
        )
        now = time.monotonic()
        if now >= self._next_stats:
            self._next_stats = now + _STATS_INTERVAL_S
            self._publish_stats(source, now)

    def _start(self, config: SourceConfig) -> None:
        self._release()
        self._config = config
        self._error = None
        source = self._factory(config)
        source.stats.max_drop_events = 16
        try:
            source.open()
        except Exception as exc:
            source.close()
            error = _explain_open_failure(exc)
            log.warning("could not open %s: %s", config.kind, exc)
            self._fail(error)
            raise error from exc
        self._source = source
        self._stream = source.stream(block_size_for(config.sample_rate))
        self._epoch += 1
        self._started_at = time.monotonic()
        self._next_stats = self._started_at + _STATS_INTERVAL_S
        self._row_marks.clear()
        self._publish_state()

    def _stop(self) -> None:
        self._release()
        self._error = None
        self._publish_state()

    def _tune(self, center_freq: float) -> None:
        try:
            check_center_freq(self._config.kind, center_freq, self._config.direct_sampling)
        except ValueError as exc:
            raise EngineError("invalid", str(exc)) from exc
        if self._source is not None:
            if not isinstance(self._source, TunableSource):
                raise EngineError("invalid", "this source has a fixed frequency")
            self._source.tune(center_freq)
        self._config = self._config.model_copy(update={"center_freq": center_freq})
        self._publish_state()

    def _set_spectrum(self, settings: SpectrumSettings) -> None:
        self._rows.settings = settings
        self._row_marks.clear()
        self._publish_state()

    def _fail(self, error: EngineError) -> None:
        self._release()
        self._error = error
        self._publish_state()

    def _release(self) -> None:
        """Close stream and source. Never raises."""
        stream, self._stream = self._stream, None
        source, self._source = self._source, None
        for closeable in (stream, source):
            if closeable is not None:
                try:
                    closeable.close()
                except Exception:
                    log.exception("error while closing the source")

    # -- output --------------------------------------------------------------------------------
    def _make_rows(self, block: IqBlock) -> None:  # spectrum thread
        for seq, frame in self._rows.process(block):
            self._listener.on_row(seq, frame)

    def _publish_state(self) -> None:
        source = self._source
        self._listener.on_state(
            {
                "type": "state",
                "running": source is not None,
                "source": self._config.model_dump(),
                "hardware": source.info().hardware if source is not None else None,
                "spectrum": self._rows.settings.model_dump(),
                "error": (
                    {"code": self._error.code, "message": self._error.message}
                    if self._error
                    else None
                ),
            }
        )

    def _publish_stats(self, source: SampleSource, now: float) -> None:
        s = source.stats
        rows = self._rows.rows
        self._row_marks.append((now, rows))
        t0, n0 = self._row_marks[0]
        total = s.samples_delivered + s.dropped_samples
        self._listener.on_stats(
            {
                "type": "stats",
                "uptime_s": now - self._started_at,
                # Lost between the dongle and the engine: gone for every consumer.
                "dropped_samples": s.dropped_samples,
                # Skipped by the display only.
                "skipped_blocks": self._spectrum.skipped,
                "rows_per_s": (rows - n0) / (now - t0) if now > t0 else None,
                # How far the stream trails real time. Grows if this machine can't keep up.
                "behind_s": max(0.0, now - self._started_at - total / source.sample_rate),
            }
        )
