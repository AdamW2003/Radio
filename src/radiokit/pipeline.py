"""Glue: run a source into one or more sinks.

    source ──blocks──▶ [sink, sink, DemodSink(demod ─▶ audio sinks), DecoderSink(...)]

:func:`run_pipeline` handles exact sample counts and durations, forwarding of dropped-sample
events (so recorders can annotate gaps), Ctrl+C (sinks are always closed, so SigMF metadata
is written), and progress callbacks.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from radiokit.dsp.types import ComplexArray, FloatArray
from radiokit.sinks.base import Sink
from radiokit.sources.base import DEFAULT_BLOCK_SIZE, DropEvent, SampleSource

if TYPE_CHECKING:
    from radiokit.decoders.base import Decoder, Detection
    from radiokit.demod.base import Demodulator

__all__ = ["DecoderSink", "DemodSink", "PipelineResult", "limited_stream", "run_pipeline"]


@dataclass
class PipelineResult:
    """Outcome of :func:`run_pipeline`."""

    samples: int = 0
    blocks: int = 0
    elapsed_s: float = 0.0
    dropped_samples: int = 0
    drop_events: list[DropEvent] = field(default_factory=list)
    interrupted: bool = False


def limited_stream(
    source: SampleSource, block_size: int = DEFAULT_BLOCK_SIZE, num_samples: int | None = None
) -> Generator[ComplexArray, None, None]:
    """Iterate ``source.stream(block_size)``, stopping after exactly ``num_samples`` samples.

    The underlying generator is closed on exit, which stops hardware streaming promptly.
    """
    gen = source.stream(block_size)
    with contextlib.closing(gen):
        if num_samples is None:
            yield from gen
            return
        remaining = num_samples
        if remaining <= 0:
            return
        for block in gen:
            if block.size >= remaining:
                yield block[:remaining]
                return
            remaining -= block.size
            yield block


def run_pipeline(
    source: SampleSource,
    sinks: Sequence[Sink[ComplexArray]],
    *,
    num_samples: int | None = None,
    duration_s: float | None = None,
    block_size: int = DEFAULT_BLOCK_SIZE,
    on_block: Callable[[PipelineResult], None] | None = None,
    catch_interrupt: bool = True,
) -> PipelineResult:
    """Stream ``source`` into every sink until the source ends or the limit is reached.

    The source is opened if necessary and closed afterwards if this function opened it. Sinks
    are opened and always closed (even on Ctrl+C or errors).

    Args:
        source: Where samples come from.
        sinks: IQ sinks. Use :class:`DemodSink` / :class:`DecoderSink` to attach processing.
        num_samples: Stop after this many samples.
        duration_s: Alternative to ``num_samples``, in seconds of signal (not wall time).
        block_size: Samples per block.
        on_block: Called after each block with the running :class:`PipelineResult`.
        catch_interrupt: Treat Ctrl+C as a normal stop (``result.interrupted = True``).
    """
    if duration_s is not None:
        if num_samples is not None:
            raise ValueError("give num_samples or duration_s, not both")
        num_samples = round(duration_s * source.sample_rate)
    result = PipelineResult()
    opened_here = not source.is_open
    t0 = time.monotonic()
    forwarded = 0

    def forward_drops() -> None:
        nonlocal forwarded
        events = source.stats.drop_events
        for ev in events[forwarded:]:
            for sink in sinks:
                sink.on_dropped(ev.sample_index, ev.dropped_samples)
        forwarded = len(events)

    with contextlib.ExitStack() as stack:
        if opened_here:
            source.open()
            stack.callback(source.close)
        for sink in sinks:
            stack.enter_context(sink)
        try:
            for block in limited_stream(source, block_size, num_samples):
                forward_drops()  # gaps are reported before the block that follows them
                for sink in sinks:
                    sink.write(block)
                result.samples += block.size
                result.blocks += 1
                if on_block is not None:
                    result.elapsed_s = time.monotonic() - t0
                    result.dropped_samples = source.stats.dropped_samples
                    on_block(result)
        except KeyboardInterrupt:
            if not catch_interrupt:
                raise
            result.interrupted = True
        forward_drops()  # drops after the final block
    result.elapsed_s = time.monotonic() - t0
    result.dropped_samples = source.stats.dropped_samples
    result.drop_events = list(source.stats.drop_events)
    return result


class DemodSink(Sink[ComplexArray]):
    """IQ sink that demodulates each block and forwards audio to audio sinks."""

    def __init__(self, demod: Demodulator, audio_sinks: Sequence[Sink[FloatArray]]) -> None:
        super().__init__()
        self.demod = demod
        self.audio_sinks = list(audio_sinks)
        self.audio_samples = 0

    def open(self) -> None:
        for s in self.audio_sinks:
            s.open()
        super().open()

    def write(self, block: ComplexArray) -> None:
        audio = self.demod.process(block)
        if audio.size:
            self.audio_samples += audio.shape[0]
            for s in self.audio_sinks:
                s.write(audio)

    def close(self) -> None:
        errors: list[BaseException] = []
        for s in self.audio_sinks:
            try:
                s.close()
            except Exception as exc:  # close all sinks even if one fails
                errors.append(exc)
        super().close()
        if errors:
            raise errors[0]


class DecoderSink(Sink[ComplexArray]):
    """IQ sink that runs a decoder and reports each :class:`Detection` to a callback."""

    def __init__(
        self, decoder: Decoder, on_detection: Callable[[Detection], Any] | None = None
    ) -> None:
        super().__init__()
        self.decoder = decoder
        self.on_detection = on_detection
        self.detections: list[Detection] = []

    def _emit(self, dets: Sequence[Detection]) -> None:
        for d in dets:
            self.detections.append(d)
            if self.on_detection is not None:
                self.on_detection(d)

    def write(self, block: ComplexArray) -> None:
        self._emit(self.decoder.process(block))

    def on_dropped(self, sample_index: int, dropped_samples: int) -> None:
        self.decoder.skip(dropped_samples)

    def close(self) -> None:
        if self._is_open:
            self._emit(self.decoder.flush())
        super().close()
