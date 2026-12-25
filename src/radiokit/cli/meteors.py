"""What ``radio meteors`` prints and saves."""

from __future__ import annotations

import datetime as dt
import json
import time
from collections import Counter, deque
from pathlib import Path

from rich.console import Console

from radiokit.dsp.types import ComplexArray
from radiokit.meteors.channel import NARROW_RATE
from radiokit.meteors.classify import PROBABLE, EchoKind, Judge, Verdict
from radiokit.meteors.clock import StreamClock
from radiokit.meteors.echo import Echo
from radiokit.meteors.listener import OVERLOAD, Listener
from radiokit.meteors.transmitters import Transmitter, user_transmitters_path
from radiokit.pipeline import PipelineResult
from radiokit.sinks import SigMFRecorder
from radiokit.sinks.base import Sink
from radiokit.sources.base import SampleSource, SourceInfo
from radiokit.sources.file import FileSource
from radiokit.units import format_duration

__all__ = ["KIND_NAMES", "EchoPrinter", "NarrowSaver", "stored_place"]

_CHECKPOINT_S = 60.0

KIND_NAMES: dict[EchoKind, str] = {
    "short": "short trail",
    "long": "long trail",
    "head": "head echo",
    "moving": "aircraft or satellite",
    "interference": "interference",
    "unclear": "unclear",
}


class NarrowSaver(Sink[ComplexArray]):
    """Saves the narrow band around a transmitter's carrier as a SigMF recording.

    Its name and contents tell the time and the frequency, and nothing about the place.
    """

    def __init__(self, path: Path, transmitter: Transmitter, info: SourceInfo) -> None:
        super().__init__()
        self._recorder = SigMFRecorder(
            path,
            sample_rate=NARROW_RATE,
            center_freq=transmitter.freq,
            datatype="ci16_le",
            hardware=info.hardware,
            gain_db=info.gain_db,
            description="Narrow band around a carrier, for meteor echoes",
        )
        self.path = self._recorder.meta_path
        self._next_checkpoint = _CHECKPOINT_S

    def open(self) -> None:
        self._recorder.open()
        super().open()

    def write(self, block: ComplexArray) -> None:
        self._recorder.write(block)
        if self._recorder.samples_written / NARROW_RATE >= self._next_checkpoint:
            self._recorder.checkpoint()  # so that even a power cut leaves a readable recording
            self._next_checkpoint *= 2

    def on_dropped(self, sample_index: int, dropped_samples: int) -> None:
        self._recorder.on_dropped(self._recorder.samples_written, dropped_samples)

    def close(self) -> None:
        self._recorder.close()
        super().close()


class EchoPrinter(Sink[ComplexArray]):
    """Finds echoes in the samples of ``source`` and prints them.

    Raises:
        ValueError: If the transmitter is outside the band of the source, or its sample rate
            can't be used.
    """

    def __init__(
        self,
        source: SampleSource,
        transmitter: Transmitter,
        console: Console,
        json_out: bool = False,
    ) -> None:
        super().__init__()
        self._console = console
        self._json = json_out
        self._transmitter = transmitter
        self._rate = source.sample_rate
        self._listener = Listener(
            source.sample_rate,
            transmitter.freq - source.center_freq,
            transmitter.kind,
            on_narrow=self._save,
        )
        self._judge = Judge(transmitter.freq, transmitter.kind)
        self._clock: StreamClock | None = StreamClock()
        self._started = 0.0
        #: Where samples are missing in a recording, and how many.
        self._gaps: deque[tuple[int, int]] = deque()
        self._position = 0
        if isinstance(source, FileSource):
            self._clock = None
            self._started = _started(source)
            self._gaps.extend(_gaps(source))
        self._warned = False
        self._counts: Counter[EchoKind] = Counter()
        #: Also gets the narrow band.
        self.on_narrow: NarrowSaver | None = None

    def _save(self, narrow: ComplexArray) -> None:
        if self.on_narrow is not None:
            self.on_narrow.write(narrow)

    def write(self, block: ComplexArray) -> None:
        while self._gaps and self._gaps[0][0] < self._position + block.size:
            at, lost = self._gaps.popleft()
            before = max(0, at - self._position)
            if before:
                self._listen(block[:before])
            self.on_dropped(at, lost)
            self._position += before
            block = block[before:]
        self._listen(block)
        self._position += block.size

    def _listen(self, block: ComplexArray) -> None:
        echoes = self._listener.process(block)
        if self._clock is not None:
            self._clock.arrived(self._listener.received_s, time.time())
        if self._listener.clipped > OVERLOAD and not self._warned and not self._json:
            self._warned = True
            self._console.print("[yellow]The receiver is overloaded: try a lower --gain.[/]")
        self._print(echoes)

    def on_dropped(self, sample_index: int, dropped_samples: int) -> None:
        self._print(self._listener.skip(dropped_samples))
        if self.on_narrow is not None:
            lost = round(dropped_samples / self._rate * NARROW_RATE)
            self.on_narrow.on_dropped(0, lost)

    def close(self) -> None:
        if self._is_open:
            self._print(self._listener.flush())
        super().close()

    def _time_of(self, stream_s: float) -> dt.datetime:
        unix = self._clock.time_of(stream_s) if self._clock else self._started + stream_s
        return dt.datetime.fromtimestamp(unix, dt.UTC)

    def _print(self, echoes: list[Echo]) -> None:
        for echo in echoes:
            verdict = self._judge.judge(echo)
            self._counts[verdict.kind] += 1
            when = self._time_of(echo.start_s)
            if self._json:
                print(json.dumps(self._as_json(echo, verdict, when)), flush=True)
                continue
            shift = "         " if echo.shift_hz is None else f"{echo.shift_hz:+6.0f} Hz"
            self._console.print(
                f"{when:%Y-%m-%d %H:%M:%S}.{when.microsecond // 100_000} UTC "
                f"{echo.length_s:6.2f} s {echo.peak_db:3.0f} dB {shift}  "
                f"[bold]{KIND_NAMES[verdict.kind]}[/]: {verdict.reason}",
                highlight=False,
                soft_wrap=True,
            )

    def _as_json(self, echo: Echo, verdict: Verdict, when: dt.datetime) -> dict[str, object]:
        def rounded(value: float | None) -> float | None:
            return None if value is None else round(value, 1)

        return {
            "time": when.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "freq_hz": self._transmitter.freq,
            "length_s": round(echo.length_s, 3),
            "peak_db": rounded(echo.peak_db),
            "shift_hz": rounded(echo.shift_hz),
            "drift_hz_s": rounded(echo.drift_hz_s),
            "width_hz": rounded(echo.width_hz),
            "decay_db_s": rounded(echo.decay_db_s),
            # Inferred, all others are received:
            "probable_meteor": verdict.probable_meteor,
            "type": verdict.kind,
            "reason": verdict.reason,
        }

    def print_summary(self, result: PipelineResult) -> None:
        """What happened, after it has ended."""
        listened = result.samples / self._rate
        meteors = sum(self._counts[kind] for kind in PROBABLE)
        others = self._counts.total() - meteors
        self._console.print(
            f"{meteors} probable meteor(s) and {others} other echo(es) in "
            f"{format_duration(listened)}"
        )
        noise = self._listener.detector.noise_db
        if noise is None:
            self._console.print("[yellow]That was too short even to measure the noise.[/]")
        if result.dropped_samples:
            lost = format_duration(result.dropped_samples / self._rate)
            self._console.print(f"[yellow]{lost} of the signal was lost.[/]")


def stored_place() -> tuple[float, float] | None:
    """The location entered in the browser interface, if there is one. It is never printed."""
    from radiokit.server.config import read_settings

    try:
        text = (user_transmitters_path().parent / "station.json").read_text("utf-8")
        location = read_settings(text)[0].location
    except (OSError, ValueError):
        return None
    return (location.latitude, location.longitude) if location else None


def _gaps(source: FileSource) -> list[tuple[int, int]]:
    """Where samples were lost while recording, as our recorder notes it."""
    found = []
    for note in source.recording.annotations:
        lost = note.get("radiokit:dropped_samples")
        if lost:
            found.append((int(note.get("core:sample_start", 0)), int(lost)))
    return sorted(found)


def _started(source: FileSource) -> float:
    """When a recording was made, or 1970 if it doesn't say."""
    try:
        when = dt.datetime.fromisoformat(source.recording.datetime or "")
    except ValueError:
        return 0.0
    return (when if when.tzinfo else when.replace(tzinfo=dt.UTC)).timestamp()
