"""Play back recordings (SigMF or raw IQ files) as a stream.

Data is read in blocks from disk, never loaded whole. With ``realtime=True`` playback is
throttled to the recording's sample rate, so downstream code sees the same pacing as a live
dongle (useful for testing live views and audio paths).
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from radiokit.dsp.convert import RAW_EXTENSIONS, bytes_per_sample, from_datatype
from radiokit.dsp.types import ComplexArray
from radiokit.sources.base import SampleSource, SourceInfo

__all__ = ["FileSource", "RecordingInfo", "read_recording_info", "resolve_sigmf_paths"]

SIGMF_META_EXT = ".sigmf-meta"
SIGMF_DATA_EXT = ".sigmf-data"


def resolve_sigmf_paths(path: str | Path) -> tuple[Path, Path]:
    """Return ``(meta_path, data_path)`` for a SigMF recording given either file or the stem."""
    p = Path(path)
    name = p.name
    for ext in (SIGMF_META_EXT, SIGMF_DATA_EXT):
        if name.endswith(ext):
            stem = p.with_name(name[: -len(ext)])
            break
    else:
        stem = p
    return stem.with_name(stem.name + SIGMF_META_EXT), stem.with_name(stem.name + SIGMF_DATA_EXT)


@dataclass
class RecordingInfo:
    """Parsed summary of a recording."""

    data_path: Path
    datatype: str
    sample_rate: float
    center_freq: float
    num_samples: int
    meta_path: Path | None = None
    hardware: str = ""
    datetime: str | None = None
    description: str = ""
    recorder: str = ""
    captures: list[dict[str, Any]] = field(default_factory=list)
    annotations: list[dict[str, Any]] = field(default_factory=list)
    global_meta: dict[str, Any] = field(default_factory=dict)

    @property
    def duration_s(self) -> float:
        """Recording length in seconds."""
        return self.num_samples / self.sample_rate if self.sample_rate else 0.0


def read_recording_info(
    path: str | Path,
    *,
    sample_rate: float | None = None,
    center_freq: float | None = None,
    datatype: str | None = None,
) -> RecordingInfo:
    """Inspect a SigMF recording or raw IQ file.

    For SigMF, metadata comes from the ``.sigmf-meta`` file and must not be overridden. For raw
    files (``.cu8``, ``.cs8``, ``.cs16``, ``.cf32``, ...), ``sample_rate`` is required and
    ``datatype`` is inferred from the extension unless given.
    """
    p = Path(path)
    meta_path, data_path = resolve_sigmf_paths(p)
    if meta_path.exists():
        # Parse JSON directly: cheap, and tolerant of extension namespaces. The SigMF schema
        # is validated when *writing* (see SigMFRecorder).
        meta = json.loads(meta_path.read_text())
        g = meta.get("global", {})
        captures = meta.get("captures", [])
        dt = g.get("core:datatype")
        if dt is None:
            raise ValueError(f"{meta_path}: missing core:datatype")
        if not data_path.exists():
            dataset = g.get("core:dataset")
            if dataset:
                data_path = meta_path.with_name(dataset)
        if not data_path.exists():
            raise FileNotFoundError(f"data file for {meta_path} not found ({data_path})")
        bps = bytes_per_sample(dt)
        rate = float(g.get("core:sample_rate", 0.0))
        if not rate:
            raise ValueError(f"{meta_path}: missing core:sample_rate")
        cap0 = captures[0] if captures else {}
        return RecordingInfo(
            data_path=data_path,
            meta_path=meta_path,
            datatype=dt,
            sample_rate=rate,
            center_freq=float(cap0.get("core:frequency", 0.0)),
            num_samples=data_path.stat().st_size // bps,
            hardware=g.get("core:hw", ""),
            datetime=cap0.get("core:datetime"),
            description=g.get("core:description", ""),
            recorder=g.get("core:recorder", ""),
            captures=captures,
            annotations=meta.get("annotations", []),
            global_meta=g,
        )

    if not p.exists():
        raise FileNotFoundError(f"recording not found: {p} (looked for {meta_path} too)")
    dt = datatype or RAW_EXTENSIONS.get(p.suffix.lower())
    if dt is None:
        raise ValueError(
            f"cannot infer sample format of {p.name}; pass datatype= (one of cu8, ci8, ci16_le, "
            f"cf32_le) or use an extension like {', '.join(RAW_EXTENSIONS)}"
        )
    if sample_rate is None:
        raise ValueError(f"{p.name} is a raw IQ file: the sample rate must be given")
    return RecordingInfo(
        data_path=p,
        datatype=dt,
        sample_rate=float(sample_rate),
        center_freq=float(center_freq or 0.0),
        num_samples=p.stat().st_size // bytes_per_sample(dt),
    )


class FileSource(SampleSource):
    """Stream samples from a SigMF recording or a raw IQ file.

    Args:
        path: ``.sigmf-meta``, ``.sigmf-data``, the SigMF stem, or a raw file.
        sample_rate, center_freq, datatype: Required/optional for raw files only.
        realtime: Throttle to the sample rate, like a live source.
        loop: Restart at the end of the file (endless stream).
        start_s: Skip this many seconds at the start.
        duration_s: Stop after this many seconds.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        sample_rate: float | None = None,
        center_freq: float | None = None,
        datatype: str | None = None,
        realtime: bool = False,
        loop: bool = False,
        start_s: float = 0.0,
        duration_s: float | None = None,
    ) -> None:
        super().__init__()
        self.recording = read_recording_info(
            path, sample_rate=sample_rate, center_freq=center_freq, datatype=datatype
        )
        self.realtime = realtime
        self.loop = loop
        self.start_sample = round(start_s * self.recording.sample_rate)
        self.stop_sample = self.recording.num_samples
        if duration_s is not None:
            end = self.start_sample + round(duration_s * self.recording.sample_rate)
            self.stop_sample = min(self.stop_sample, end)
        self._fh: Any = None
        self._position = self.start_sample
        self._seek_to: int | None = None

    @property
    def sample_rate(self) -> float:
        return self.recording.sample_rate

    @property
    def center_freq(self) -> float:
        return self.recording.center_freq

    @property
    def num_samples(self) -> int:
        """Number of samples one pass will deliver."""
        return max(0, self.stop_sample - self.start_sample)

    @property
    def position_s(self) -> float:
        """Where in the recording the next block comes from, in seconds from its beginning."""
        pos = self._position if self._seek_to is None else self._seek_to
        return pos / self.sample_rate

    def seek(self, position_s: float) -> None:
        """Make the next :meth:`stream` call begin here instead of at ``start_s``.

        A stream that is already running isn't affected.
        """
        pos = round(position_s * self.sample_rate)
        self._seek_to = min(max(pos, self.start_sample), max(self.start_sample, self.stop_sample))

    def info(self) -> SourceInfo:
        r = self.recording
        return SourceInfo(
            sample_rate=r.sample_rate,
            center_freq=r.center_freq,
            native_datatype=r.datatype,
            hardware=r.hardware or f"file playback: {r.data_path.name}",
            extra={"source_file": str(r.data_path)},
        )

    def open(self) -> None:
        if self._fh is None:
            self._fh = self.recording.data_path.open("rb")
        super().open()

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None
        super().close()

    def _stream(self, block_size: int) -> Iterator[ComplexArray]:
        bps = bytes_per_sample(self.recording.datatype)
        t0 = time.monotonic()
        delivered = 0
        first, self._seek_to = self._seek_to, None
        while True:
            pos = self.start_sample if first is None else first
            first = None
            self._fh.seek(pos * bps)
            while pos < self.stop_sample:
                n = min(block_size, self.stop_sample - pos)
                raw = self._fh.read(n * bps)
                if not raw:
                    break
                usable = len(raw) - len(raw) % bps
                block = from_datatype(raw[:usable], self.recording.datatype)
                pos += block.size
                self._position = pos
                delivered += block.size
                if self.realtime:
                    delay = t0 + delivered / self.sample_rate - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)
                yield block
            if not self.loop or self.num_samples == 0:
                return
