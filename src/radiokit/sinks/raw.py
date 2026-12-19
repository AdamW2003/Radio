"""Raw IQ recorder (headerless ``.cu8`` / ``.cf32`` like ``rtl_sdr`` or GNU Radio file sinks)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from radiokit.dsp.convert import to_datatype
from radiokit.dsp.types import ComplexArray
from radiokit.sinks.base import Sink

__all__ = ["RawRecorder"]

_EXT_FOR = {"cu8": ".cu8", "ci8": ".cs8", "ci16_le": ".cs16", "cf32_le": ".cf32"}
_ALIASES = {"cf32": "cf32_le", "cs16": "ci16_le", "cs8": "ci8"}


class RawRecorder(Sink[ComplexArray]):
    """Write headerless interleaved IQ. Metadata (rate, frequency) is *not* stored, so prefer
    :class:`~radiokit.sinks.SigMFRecorder` unless another tool needs raw files.

    Args:
        path: Output file. If it has no suffix, one matching ``datatype`` is added.
        datatype: ``cu8`` (``rtl_sdr`` compatible) or ``cf32_le`` (GNU Radio ``gr_complex``).
        overwrite: Replace an existing file.
    """

    def __init__(self, path: str | Path, datatype: str = "cu8", overwrite: bool = False) -> None:
        super().__init__()
        datatype = _ALIASES.get(datatype, datatype)
        if datatype not in _EXT_FOR:
            raise ValueError(f"datatype must be one of {tuple(_EXT_FOR)}")
        p = Path(path)
        self.path = p if p.suffix else p.with_suffix(_EXT_FOR[datatype])
        self.datatype = datatype
        self.overwrite = overwrite
        self.samples_written = 0
        self._fh: Any = None

    def open(self) -> None:
        if self._fh is not None:
            return
        if self.path.exists() and not self.overwrite:
            raise FileExistsError(f"{self.path} exists")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("wb")
        super().open()

    def write(self, block: ComplexArray) -> None:
        if self._fh is None:
            self.open()
        self._fh.write(to_datatype(block, self.datatype))
        self.samples_written += block.size

    def close(self) -> None:
        if self._fh is not None:
            self._fh.close()
            self._fh = None
        super().close()
