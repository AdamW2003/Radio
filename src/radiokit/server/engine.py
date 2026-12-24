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
from typing import Any, Literal, Protocol

import numpy as np

from radiokit.device import TUNER_FREQ_RANGE, LibrtlsdrUnavailableError
from radiokit.dsp.types import ComplexArray
from radiokit.server.config import (
    SourceConfig,
    SpectrumSettings,
    block_size_for,
    build_source,
    check_center_freq,
)
from radiokit.server.protocol import encode_audio
from radiokit.server.receiver import (
    AUDIO_RATE,
    AudioChunk,
    Receiver,
    ReceiverSettings,
    channel_fits,
    place_center,
)
from radiokit.server.spectrum import RowMaker
from radiokit.server.workers import BlockWorker, IqBlock
from radiokit.sources.base import SampleSource, TunableSource
from radiokit.sources.rtlsdr import RtlSdrSource

__all__ = ["Engine", "EngineError", "EngineListener"]

log = logging.getLogger(__name__)

_STATS_INTERVAL_S = 0.5
#: Commands waiting for the engine; more than this means it is stuck.
_MAX_COMMANDS = 64
#: Spectrum backlog before old blocks are skipped (~0.45 s at 14 ms per block).
_SPECTRUM_QUEUE = 32
#: Audio backlog before blocks are skipped (~0.9 s). Skipped blocks are audible gaps.
_AUDIO_QUEUE = 64
_METER_INTERVAL_S = 0.1


class EngineListener(Protocol):
    """Receives engine output. Called from engine threads; must return quickly."""

    def on_row(self, seq: int, frame: bytes) -> None: ...

    def on_audio(self, seconds: float, frame: bytes) -> None: ...

    def on_meter(self, meter: dict[str, Any]) -> None: ...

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
        receiver: Initial receiver settings.
    """

    def __init__(
        self,
        listener: EngineListener,
        source_factory: Callable[[SourceConfig], SampleSource] = build_source,
        config: SourceConfig | None = None,
        receiver: ReceiverSettings | None = None,
    ) -> None:
        self._listener = listener
        self._factory = source_factory
        self._commands: queue.Queue[tuple[Callable[[], None], Future[None]]] = queue.Queue(
            _MAX_COMMANDS
        )
        self._closing = False
        self._thread = threading.Thread(target=self._run, name="radiokit-engine", daemon=True)

        # Everything below is only touched by the engine thread.
        self._config = config or SourceConfig(kind="simulated", center_freq=100.35e6)
        self._bias_tee = False  # wanted state; only ever set by an explicit, confirmed command
        self._source: SampleSource | None = None
        self._stream: Generator[ComplexArray, None, None] | None = None
        self._error: EngineError | None = None
        self._epoch = 0
        self._started_at = 0.0
        self._next_stats = 0.0
        self._row_marks: deque[tuple[float, int]] = deque(maxlen=6)

        self._rows = RowMaker(SpectrumSettings())
        self._spectrum = BlockWorker("spectrum", self._make_rows, _SPECTRUM_QUEUE)
        self._receiver = Receiver(receiver or ReceiverSettings(freq=100.1e6))
        self._audio = BlockWorker("audio", self._make_audio, _AUDIO_QUEUE)
        self._audio_seq = 0  # this and the next are only touched by the audio thread
        self._metered: list[AudioChunk] = []

    # -- lifecycle (any thread) ----------------------------------------------------------------
    def launch(self) -> None:
        """Start the engine's threads (idle until :meth:`start`)."""
        self._spectrum.start()
        self._audio.start()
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
        self._audio.stop()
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

    def start(self, config: SourceConfig, receiver: ReceiverSettings | None = None) -> Future[None]:
        """Open ``config`` (replacing the current source). Fails with :class:`EngineError`.

        If the channel to listen to isn't inside the band, the hardware is tuned elsewhere.
        """
        return self._submit(lambda: self._start(config, receiver))

    def stop(self) -> Future[None]:
        """Close the source."""
        return self._submit(self._stop)

    def set_receiver(self, settings: ReceiverSettings) -> Future[None]:
        """Change what is received. The hardware only moves if the channel is out of band."""
        return self._submit(lambda: self._set_receiver(settings))

    def set_center(self, center_freq: float) -> Future[None]:
        """Move the hardware center frequency (while stopped: the one to start at).

        The receiver stays on its frequency if that is still captured; otherwise it moves along.
        """
        return self._submit(lambda: self._set_center(center_freq))

    def set_gain(self, gain: float | Literal["auto"]) -> Future[None]:
        """Set the tuner gain; a number is snapped to the nearest valid step."""
        return self._submit(lambda: self._set_gain(gain))

    def set_ppm(self, ppm: int) -> Future[None]:
        """Set the frequency correction (while stopped: the one to start with)."""
        return self._submit(lambda: self._set_ppm(ppm))

    def set_bias_tee(self, on: bool, confirmed: bool = False) -> Future[None]:
        """Switch 4.5 V on the antenna port. Switching it on needs ``confirmed=True``."""
        return self._submit(lambda: self._set_bias_tee(on, confirmed))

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
        block = IqBlock(
            samples=samples,
            sample_index=stats.samples_delivered - samples.size + stats.dropped_samples,
            center_freq=source.block_center_freq,
            sample_rate=source.sample_rate,
            epoch=self._epoch,
        )
        self._audio.offer(block)
        self._spectrum.offer(block)
        now = time.monotonic()
        if now >= self._next_stats:
            self._next_stats = now + _STATS_INTERVAL_S
            self._publish_stats(source, now)

    def _start(self, config: SourceConfig, receiver: ReceiverSettings | None = None) -> None:
        old = self._config
        same_dongle = config.kind == "rtlsdr" and (old.kind, old.device_index) == (
            config.kind,
            config.device_index,
        )
        bias_tee = self._bias_tee and same_dongle and self._source is not None
        self._release()
        self._bias_tee = False
        wanted = receiver or self._receiver.settings
        if not channel_fits(wanted.freq, wanted.bandwidth, config.center_freq, config.sample_rate):
            center = place_center(wanted.freq, wanted.bandwidth, config.sample_rate)
            self._check_center(config, center)
            config = config.model_copy(update={"center_freq": center})
        self._receiver.settings = wanted
        self._config = config
        self._error = None
        source = self._factory(config)
        source.stats.max_drop_events = 16
        try:
            source.open()
            if bias_tee and isinstance(source, RtlSdrSource):
                source.set_bias_tee(True)  # restarted, e.g. for a new rate: keep the LNA powered
                self._bias_tee = True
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
        self._bias_tee = False
        self._error = None
        self._publish_state()

    @staticmethod
    def _check_center(config: SourceConfig, center_freq: float) -> None:
        try:
            check_center_freq(config.kind, center_freq, config.direct_sampling)
        except ValueError as exc:
            raise EngineError("invalid", str(exc)) from exc

    def _adjust(self, change: Callable[[SampleSource], None]) -> None:
        """Change something on the open source.

        pyrtlsdr closes the dongle whenever a setting is refused, so after a failure it is
        reopened with the settings that worked.
        """
        if self._source is None:
            return
        try:
            change(self._source)
        except EngineError:
            raise
        except Exception as exc:
            log.warning("the radio refused a setting: %s", exc)
            self._start(self._config)  # raises, and reports, if the dongle is really gone
            raise EngineError("rejected", f"The radio refused that setting: {exc}") from exc

    def _move_hardware(self, center_freq: float) -> None:
        self._check_center(self._config, center_freq)

        def move(source: SampleSource) -> None:
            if not isinstance(source, TunableSource):
                raise EngineError("invalid", "this source has a fixed frequency")
            source.tune(center_freq)

        self._adjust(move)
        self._config = self._config.model_copy(update={"center_freq": center_freq})

    def _set_receiver(self, settings: ReceiverSettings) -> None:
        config = self._config
        freq, bandwidth, rate = settings.freq, settings.bandwidth, config.sample_rate
        if not channel_fits(freq, bandwidth, config.center_freq, rate):
            self._move_hardware(place_center(freq, bandwidth, rate))
        self._receiver.settings = settings
        self._publish_state()

    def _set_center(self, center_freq: float) -> None:
        config, settings = self._config, self._receiver.settings
        self._move_hardware(center_freq)
        if not channel_fits(settings.freq, settings.bandwidth, center_freq, config.sample_rate):
            freq = center_freq + settings.freq - config.center_freq
            freq = min(max(freq, 0.0), TUNER_FREQ_RANGE[1])
            self._receiver.settings = settings.model_copy(update={"freq": freq})
        self._publish_state()

    def _tuner(self) -> RtlSdrSource:
        if not isinstance(self._source, RtlSdrSource):
            raise EngineError("invalid", "only a running dongle has this control")
        return self._source

    def _set_gain(self, gain: float | Literal["auto"]) -> None:
        tuner = self._tuner()
        if gain != "auto" and tuner.valid_gains_db:
            gain = min(tuner.valid_gains_db, key=lambda g: abs(g - float(gain)))
        self._adjust(lambda _: tuner.set_gain(gain))
        self._config = self._config.model_copy(update={"gain": gain})
        self._publish_state()

    def _set_ppm(self, ppm: int) -> None:
        if self._config.kind != "rtlsdr":
            raise EngineError("invalid", "only a dongle has this control")
        if self._source is not None:
            tuner = self._tuner()
            self._adjust(lambda _: tuner.set_ppm(ppm))
        self._config = self._config.model_copy(update={"ppm": ppm})
        self._publish_state()

    def _set_bias_tee(self, on: bool, confirmed: bool) -> None:
        tuner = self._tuner()
        if on and not confirmed:
            raise EngineError("unconfirmed", "switching the bias tee on must be confirmed")
        self._adjust(lambda _: tuner.set_bias_tee(on))
        self._bias_tee = on
        self._publish_state()

    def _set_spectrum(self, settings: SpectrumSettings) -> None:
        self._rows.settings = settings
        self._row_marks.clear()
        self._publish_state()

    def _fail(self, error: EngineError) -> None:
        self._release()
        self._bias_tee = False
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

    def _make_audio(self, block: IqBlock) -> None:  # audio thread
        chunk = self._receiver.process(block)
        if chunk.samples.size:
            frame = encode_audio(chunk.samples, self._audio_seq, block.epoch)
            self._audio_seq += 1
            self._listener.on_audio(chunk.samples.size / AUDIO_RATE, frame)
        self._metered.append(chunk)
        if sum(c.samples.size for c in self._metered) < _METER_INTERVAL_S * AUDIO_RATE:
            return
        levels = [c.level_db for c in self._metered if c.level_db is not None]
        mean = 10 * np.log10(np.mean([10 ** (db / 10) for db in levels])) if levels else None
        self._listener.on_meter(
            {
                "type": "meter",
                "level_db": None if mean is None else round(float(mean), 1),
                "squelched": chunk.squelched,
                "clipped": max(c.clipped for c in self._metered),
            }
        )
        self._metered.clear()

    def _publish_state(self) -> None:
        source = self._source
        self._listener.on_state(
            {
                "type": "state",
                "running": source is not None,
                "source": self._config.model_dump(),
                "receiver": {
                    **self._receiver.settings.model_dump(),
                    "bandwidth_hz": self._receiver.settings.bandwidth,
                },
                "tuner": (
                    {
                        "name": source.tuner,
                        "gains_db": source.valid_gains_db,
                        "gain_db": source.actual_gain_db,
                        "gain_works": source.direct_sampling == 0,
                        "bias_tee": self._bias_tee,
                    }
                    if isinstance(source, RtlSdrSource)
                    else None
                ),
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
                "skipped_audio_blocks": self._audio.skipped,
                "rows_per_s": (rows - n0) / (now - t0) if now > t0 else None,
                # How far the stream trails real time. Grows if this machine can't keep up.
                "behind_s": max(0.0, now - self._started_at - total / source.sample_rate),
            }
        )
