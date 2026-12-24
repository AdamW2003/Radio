"""The :class:`SampleSource` interface shared by hardware, file and synthetic sources."""

from __future__ import annotations

import asyncio
import contextlib
import threading
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Generator, Iterator
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any, Protocol, Self, runtime_checkable

from radiokit.dsp.types import ComplexArray

__all__ = [
    "DEFAULT_BLOCK_SIZE",
    "DropEvent",
    "SampleSource",
    "SourceInfo",
    "StreamStats",
    "TunableSource",
]

#: Default samples per block: 256 Ki samples ≈ 109 ms at 2.4 MS/s.
DEFAULT_BLOCK_SIZE = 262_144


@dataclass(frozen=True)
class DropEvent:
    """Samples lost between two delivered blocks (e.g. the consumer could not keep up).

    Attributes:
        sample_index: Index in the *delivered* stream where the gap occurs.
        dropped_samples: Number of samples lost at that point.
    """

    sample_index: int
    dropped_samples: int


@dataclass
class StreamStats:
    """Counters updated by a source while streaming.

    ``drop_events`` keeps every gap by default, so a recording can annotate them all. A source
    that streams for hours can set ``max_drop_events`` to keep only the latest ones; the
    counters stay exact.
    """

    samples_delivered: int = 0
    blocks_delivered: int = 0
    dropped_samples: int = 0
    dropped_blocks: int = 0
    drop_events: list[DropEvent] = field(default_factory=list)
    max_drop_events: int | None = None

    def record_drop(self, sample_index: int, samples: int, blocks: int = 1) -> None:
        """Register lost samples at ``sample_index`` of the delivered stream."""
        self.dropped_samples += samples
        self.dropped_blocks += blocks
        self.drop_events.append(DropEvent(sample_index, samples))
        if self.max_drop_events is not None:
            del self.drop_events[: max(0, len(self.drop_events) - self.max_drop_events)]


@dataclass
class SourceInfo:
    """Description of a source, used e.g. to fill in SigMF metadata.

    Attributes:
        sample_rate: Samples per second.
        center_freq: RF frequency of 0 Hz baseband, in Hz.
        native_datatype: SigMF datatype the samples originate as (``cu8`` for an RTL-SDR).
        hardware: Human-readable hardware description.
        gain_db: Tuner gain in dB, or ``None`` if AGC / not applicable.
        extra: Additional key/value metadata (stored under the ``radiokit:`` namespace).
    """

    sample_rate: float
    center_freq: float
    native_datatype: str = "cf32_le"
    hardware: str = ""
    gain_db: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class SampleSource(ABC):
    """A stream of complex baseband samples.

    Sources are context managers; ``open()`` acquires resources (USB device, file handle) and
    ``close()`` releases them, even on Ctrl+C::

        with RtlSdrSource(center_freq=100.1e6) as src:
            for block in src.stream(block_size=262_144):
                ...

    Subclasses implement :meth:`_stream` (and optionally :meth:`open`/:meth:`close`).
    """

    def __init__(self) -> None:
        self.stats = StreamStats()
        self._is_open = False

    # -- properties --------------------------------------------------------------------------
    @property
    @abstractmethod
    def sample_rate(self) -> float:
        """Samples per second."""

    @property
    @abstractmethod
    def center_freq(self) -> float:
        """RF frequency (Hz) corresponding to 0 Hz in the complex baseband."""

    @property
    def block_center_freq(self) -> float:
        """Center frequency at which the most recently yielded block was *acquired*.

        Differs from :attr:`center_freq` just after a retune on sources that buffer samples:
        blocks already in the buffer still belong to the old frequency.
        """
        return self.center_freq

    def info(self) -> SourceInfo:
        """Metadata describing this source."""
        return SourceInfo(sample_rate=self.sample_rate, center_freq=self.center_freq)

    # -- lifecycle ---------------------------------------------------------------------------
    @property
    def is_open(self) -> bool:
        """Whether :meth:`open` has been called (and :meth:`close` not yet)."""
        return self._is_open

    def open(self) -> None:
        """Acquire resources. Idempotent."""
        self._is_open = True

    def close(self) -> None:
        """Release resources. Idempotent and safe to call after errors."""
        self._is_open = False

    def __enter__(self) -> Self:
        self.open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    # -- streaming ---------------------------------------------------------------------------
    def stream(self, block_size: int = DEFAULT_BLOCK_SIZE) -> Generator[ComplexArray, None, None]:
        """Yield ``complex64`` blocks of (normally) ``block_size`` samples.

        The final block of a finite source may be shorter. Opens the source if needed.
        Closing the generator (or breaking out of a ``for`` loop over it and dropping it)
        stops any background acquisition.
        """
        if block_size <= 0:
            raise ValueError("block_size must be positive")
        if not self._is_open:
            self.open()
        for block in self._stream(block_size):
            self.stats.samples_delivered += block.size
            self.stats.blocks_delivered += 1
            yield block

    @abstractmethod
    def _stream(self, block_size: int) -> Iterator[ComplexArray]:
        """Produce blocks; implemented by subclasses."""

    async def astream(
        self, block_size: int = DEFAULT_BLOCK_SIZE, max_queue: int = 8
    ) -> AsyncIterator[ComplexArray]:
        """Asynchronous version of :meth:`stream` for use with ``asyncio``.

        The blocking iterator runs in a worker thread and blocks are handed to the event loop
        through a bounded queue, so slow consumers apply back-pressure (for hardware, the
        source's own USB queue then absorbs or reports the overflow).

        Example:
            >>> async def main(src):
            ...     async for block in src.astream():
            ...         ...
        """
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Any] = asyncio.Queue(max_queue)
        stop = threading.Event()
        end = object()

        def worker() -> None:
            gen = self.stream(block_size)
            try:
                for block in gen:
                    if stop.is_set():
                        break
                    asyncio.run_coroutine_threadsafe(queue.put(block), loop).result()
                item: Any = end
            except BaseException as exc:
                item = exc
            finally:
                gen.close()
            if not stop.is_set():
                with contextlib.suppress(RuntimeError):  # loop closed
                    asyncio.run_coroutine_threadsafe(queue.put(item), loop).result()

        thread = threading.Thread(target=worker, name="radiokit-astream", daemon=True)
        thread.start()
        try:
            while True:
                item = await queue.get()
                if item is end:
                    break
                if isinstance(item, BaseException):
                    raise item
                yield item
        finally:
            stop.set()
            while thread.is_alive():  # unblock a worker waiting on a full queue
                while not queue.empty():
                    queue.get_nowait()
                await asyncio.sleep(0.01)


@runtime_checkable
class TunableSource(Protocol):
    """A source that can be retuned and can capture a fixed number of samples.

    Used by the band scanner. :class:`~radiokit.sources.RtlSdrSource` and
    :class:`~radiokit.sources.SyntheticSource` implement it.
    """

    @property
    def sample_rate(self) -> float: ...

    @property
    def center_freq(self) -> float: ...

    def tune(self, freq_hz: float) -> None:
        """Retune to ``freq_hz``."""

    def capture(self, num_samples: int) -> ComplexArray:
        """Return exactly ``num_samples`` freshly acquired samples at the current tuning."""
