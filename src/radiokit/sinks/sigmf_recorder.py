"""Record IQ to SigMF (``.sigmf-data`` + ``.sigmf-meta``).

SigMF is an open, tool-agnostic format: a raw sample file plus a JSON metadata file holding
the datatype, sample rate, center frequency, timestamps, hardware and annotations. Recordings
open directly in tools like inspectrum, SigDigger, GNU Radio or Python ``sigmf``.

Data is streamed to disk block by block. The SHA-512 checksum is computed incrementally and
metadata is written on :meth:`SigMFRecorder.close`, so a recording stopped with Ctrl+C is
still valid. Call :meth:`SigMFRecorder.checkpoint` early in a long recording to make even one
cut off by a crash or power failure readable.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path
from typing import Any

import sigmf
from sigmf import SigMFFile

from radiokit import __version__
from radiokit.dsp.convert import bytes_per_sample, to_datatype
from radiokit.dsp.types import ComplexArray
from radiokit.sinks.base import Sink
from radiokit.sources.base import SourceInfo
from radiokit.sources.file import resolve_sigmf_paths

__all__ = ["RECORDABLE_DATATYPES", "SigMFRecorder"]

#: Datatypes the recorder can write (``cu8`` is the dongle's native, lossless format).
RECORDABLE_DATATYPES = ("cu8", "ci8", "ci16_le", "cf32_le")
_FORMAT_ALIASES = {"cf32": "cf32_le", "ci16": "ci16_le", "cs16": "ci16_le", "cs8": "ci8"}


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class SigMFRecorder(Sink[ComplexArray]):
    """Write ``complex64`` blocks to a SigMF recording.

    Args:
        path: Output path; ``.sigmf-meta``/``.sigmf-data`` suffixes are added (or stripped).
        sample_rate: Samples per second.
        center_freq: RF center frequency (Hz).
        datatype: ``cu8`` (default; RTL-SDR native, 2 bytes/sample, lossless for dongle data)
            or ``cf32_le`` (8 bytes/sample, any float data). ``cf32`` is accepted as alias.
        hardware: ``core:hw`` description.
        gain_db: Tuner gain (``None`` = AGC/unknown), stored as ``radiokit:gain_db``.
        description: ``core:description``.
        author: ``core:author``.
        extra: Additional global fields, stored under the ``radiokit:`` namespace.
        overwrite: Replace existing files.
        start_time: ISO-8601 UTC capture time; defaults to the time :meth:`open` is called.
    """

    def __init__(
        self,
        path: str | Path,
        sample_rate: float,
        center_freq: float,
        datatype: str = "cu8",
        hardware: str = "",
        gain_db: float | None = None,
        description: str = "",
        author: str | None = None,
        extra: dict[str, Any] | None = None,
        overwrite: bool = False,
        start_time: str | None = None,
    ) -> None:
        super().__init__()
        datatype = _FORMAT_ALIASES.get(datatype, datatype)
        if datatype not in RECORDABLE_DATATYPES:
            raise ValueError(f"datatype must be one of {RECORDABLE_DATATYPES}, got {datatype!r}")
        self.meta_path, self.data_path = resolve_sigmf_paths(path)
        self.sample_rate = float(sample_rate)
        self.center_freq = float(center_freq)
        self.datatype = datatype
        self.hardware = hardware
        self.gain_db = gain_db
        self.description = description
        self.author = author
        self.extra = dict(extra or {})
        self.overwrite = overwrite
        self.samples_written = 0
        self._annotations: list[tuple[int, int | None, dict[str, Any]]] = []
        self._fh: Any = None
        self._hash = hashlib.sha512()
        self._start_time: str | None = start_time
        self._closed = False
        self._intact = True  # False once a write failed: the checksum no longer applies

    @property
    def bytes_written(self) -> int:
        """Size of the data file so far."""
        return self.samples_written * bytes_per_sample(self.datatype)

    @classmethod
    def from_source_info(
        cls, path: str | Path, info: SourceInfo, datatype: str | None = None, **kwargs: Any
    ) -> SigMFRecorder:
        """Create a recorder pre-filled from a source's :class:`SourceInfo`.

        ``datatype`` defaults to the source's native type if recordable, else ``cf32_le``.
        """
        if datatype is None:
            datatype = (
                info.native_datatype if info.native_datatype in RECORDABLE_DATATYPES else "cf32_le"
            )
        extra = {**info.extra, **kwargs.pop("extra", {})}
        return cls(
            path,
            sample_rate=info.sample_rate,
            center_freq=info.center_freq,
            datatype=datatype,
            hardware=info.hardware,
            gain_db=info.gain_db,
            extra=extra,
            **kwargs,
        )

    def open(self) -> None:
        if self._fh is not None:
            return
        if not self.overwrite:
            for p in (self.meta_path, self.data_path):
                if p.exists():
                    raise FileExistsError(f"{p} exists (use overwrite=True / --overwrite)")
        self.data_path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.data_path.open("wb")
        self._start_time = self._start_time or _utc_now_iso()
        self._closed = False
        super().open()

    def write(self, block: ComplexArray) -> None:
        """Append a block to the data file."""
        if self._fh is None:
            self.open()
        raw = to_datatype(block, self.datatype)
        try:
            self._fh.write(raw)
        except OSError:
            self._intact = False
            raise
        self._hash.update(raw)
        self.samples_written += block.size

    def annotate(
        self,
        start: int,
        length: int | None = None,
        label: str | None = None,
        comment: str | None = None,
        freq_lower: float | None = None,
        freq_upper: float | None = None,
        **fields: Any,
    ) -> None:
        """Add a SigMF annotation (sample range, optional label/comment/frequency edges).

        Extra keyword fields are stored under the ``radiokit:`` namespace.
        """
        meta: dict[str, Any] = {}
        if label:
            meta["core:label"] = label
        if comment:
            meta["core:comment"] = comment
        if freq_lower is not None:
            meta["core:freq_lower_edge"] = float(freq_lower)
        if freq_upper is not None:
            meta["core:freq_upper_edge"] = float(freq_upper)
        for k, v in fields.items():
            meta[k if ":" in k else f"radiokit:{k}"] = v
        self._annotations.append((int(start), length, meta))

    def on_dropped(self, sample_index: int, dropped_samples: int) -> None:
        """Mark a gap in the recording where samples were lost."""
        self.annotate(
            sample_index,
            0,
            label="dropped_samples",
            comment=f"{dropped_samples} samples dropped here (consumer could not keep up)",
            dropped_samples=int(dropped_samples),
        )

    def build_metadata(self, checksum: bool = True) -> SigMFFile:
        """Construct the :class:`sigmf.SigMFFile` describing what has been written so far."""
        global_info: dict[str, Any] = {
            "core:datatype": self.datatype,
            "core:sample_rate": self.sample_rate,
            "core:version": sigmf.__specification__,
            "core:recorder": f"radiokit {__version__}",
            "core:extensions": [{"name": "radiokit", "version": __version__, "optional": True}],
        }
        if self.hardware:
            global_info["core:hw"] = self.hardware
        if self.description:
            global_info["core:description"] = self.description
        if self.author:
            global_info["core:author"] = self.author
        if self.gain_db is not None:
            global_info["radiokit:gain_db"] = float(self.gain_db)
        for k, v in self.extra.items():
            if v is not None:
                global_info[k if ":" in k else f"radiokit:{k}"] = v
        meta = SigMFFile(global_info=global_info)
        if self.samples_written:  # sigmf cannot open an empty file
            meta.set_data_file(self.data_path, skip_checksum=True)
        if checksum:
            meta.set_global_field("core:sha512", self._hash.hexdigest())
        capture: dict[str, Any] = {"core:frequency": self.center_freq}
        if self._start_time:
            capture["core:datetime"] = self._start_time
        meta.add_capture(0, capture)
        for start, length, ann in self._annotations:
            meta.add_annotation(start, length, dict(ann))
        return meta

    def checkpoint(self) -> None:
        """Write preliminary metadata (without a checksum); :meth:`close` replaces it."""
        if self._fh is None:
            self.open()
        self._fh.flush()
        self.build_metadata(checksum=False).tofile(self.meta_path, overwrite=True)

    def close(self) -> None:
        """Flush data and write the ``.sigmf-meta`` file.

        The metadata is written even if the data could not be flushed (e.g. disk full); the
        error is raised afterwards.
        """
        if self._fh is None or self._closed:
            return
        fh, self._fh = self._fh, None
        self._closed = True
        super().close()
        try:
            fh.close()
        except OSError:
            self._intact = False
            raise
        finally:
            self.build_metadata(checksum=self._intact).tofile(self.meta_path, overwrite=True)
