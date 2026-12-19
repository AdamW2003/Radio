"""Sample-format conversion.

The RTL2832U delivers interleaved **unsigned** 8-bit I/Q (``cu8``): ``I0 Q0 I1 Q1 ...`` with
zero at ~127.5. We map it to complex float in ``[-1, 1]`` with ``(x - 127.5) / 127.5``.

The mapping is exactly invertible for values that came from the dongle, so a ``cu8``
recording written from ``complex64`` blocks is lossless.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

from radiokit.dsp.types import AnyArray, ComplexArray

__all__ = [
    "SUPPORTED_DATATYPES",
    "bytes_per_sample",
    "cf32_to_cu8",
    "cu8_to_cf32",
    "from_datatype",
    "to_datatype",
]

# Lookup table: 256 entries, one per possible byte value. Indexing a LUT is ~3x faster than
# doing the float arithmetic on every byte.
_CU8_LUT = ((np.arange(256, dtype=np.float32) - np.float32(127.5)) / np.float32(127.5)).astype(
    np.float32
)

#: SigMF datatype name -> (numpy component dtype, scale to divide by, offset to subtract)
_DATATYPES: dict[str, tuple[np.dtype[np.generic], float, float]] = {
    "cu8": (np.dtype(np.uint8), 127.5, 127.5),
    "ci8": (np.dtype(np.int8), 128.0, 0.0),
    "ci16_le": (np.dtype("<i2"), 32768.0, 0.0),
    "cu16_le": (np.dtype("<u2"), 32767.5, 32767.5),
    "cf32_le": (np.dtype("<f4"), 1.0, 0.0),
    "cf64_le": (np.dtype("<f8"), 1.0, 0.0),
}

#: SigMF datatypes this package can read.
SUPPORTED_DATATYPES: tuple[str, ...] = tuple(_DATATYPES)

#: Raw-file extensions (as written by rtl_sdr, GNU Radio, etc.) -> SigMF datatype.
RAW_EXTENSIONS: dict[str, str] = {
    ".cu8": "cu8",
    ".cs8": "ci8",
    ".ci8": "ci8",
    ".cs16": "ci16_le",
    ".ci16": "ci16_le",
    ".cf32": "cf32_le",
    ".fc32": "cf32_le",
    ".cfile": "cf32_le",
}


def bytes_per_sample(datatype: str) -> int:
    """Bytes per complex sample for a SigMF datatype (e.g. ``cu8`` -> 2, ``cf32_le`` -> 8)."""
    try:
        return 2 * _DATATYPES[datatype][0].itemsize
    except KeyError:
        raise ValueError(
            f"unsupported datatype {datatype!r}; supported: {', '.join(SUPPORTED_DATATYPES)}"
        ) from None


def cu8_to_cf32(raw: bytes | bytearray | memoryview | NDArray[np.uint8]) -> ComplexArray:
    """Convert interleaved unsigned 8-bit I/Q to ``complex64`` in ``[-1, 1]``.

    Args:
        raw: Interleaved bytes ``I0 Q0 I1 Q1 ...``. Must have even length.
    """
    u8 = np.frombuffer(raw, dtype=np.uint8) if not isinstance(raw, np.ndarray) else raw
    if u8.size % 2:
        raise ValueError("cu8 buffer must contain an even number of bytes (I/Q pairs)")
    return _CU8_LUT[u8].view(np.complex64)


def cf32_to_cu8(x: ComplexArray) -> NDArray[np.uint8]:
    """Quantize ``complex64`` samples to interleaved ``cu8`` (inverse of :func:`cu8_to_cf32`).

    Values outside ``[-1, 1]`` are clipped.
    """
    f = np.ascontiguousarray(x, dtype=np.complex64).view(np.float32)
    return np.clip(np.rint(f * 127.5 + 127.5), 0, 255).astype(np.uint8)


def from_datatype(raw: bytes | bytearray | memoryview | AnyArray, datatype: str) -> ComplexArray:
    """Convert a raw buffer of a SigMF complex ``datatype`` to ``complex64`` in ``[-1, 1]``."""
    if datatype == "cu8":
        return cu8_to_cf32(raw if not isinstance(raw, np.ndarray) else raw.view(np.uint8))
    if datatype not in _DATATYPES:
        raise ValueError(
            f"unsupported datatype {datatype!r}; supported: {', '.join(SUPPORTED_DATATYPES)}"
        )
    dtype, scale, offset = _DATATYPES[datatype]
    buf = raw if not isinstance(raw, np.ndarray) else raw.view(np.uint8)
    comp = np.frombuffer(buf, dtype=dtype)
    if datatype == "cf32_le":
        return comp.astype(np.float32, copy=False).view(np.complex64).copy()
    f = (comp.astype(np.float32) - np.float32(offset)) / np.float32(scale)
    return f.view(np.complex64)


def to_datatype(x: ComplexArray, datatype: str) -> bytes:
    """Encode ``complex64`` samples as raw bytes of a SigMF ``datatype`` (``cu8`` or ``cf32_le``
    and the other supported types). Fixed-point types are clipped to their range."""
    if datatype == "cu8":
        return cf32_to_cu8(x).tobytes()
    if datatype not in _DATATYPES:
        raise ValueError(f"unsupported datatype {datatype!r}")
    dtype, scale, offset = _DATATYPES[datatype]
    f = np.ascontiguousarray(x, dtype=np.complex64).view(np.float32)
    if dtype.kind == "f":
        return f.astype(dtype).tobytes()
    info = np.iinfo(dtype)  # type: ignore[type-var]
    q = np.clip(np.rint(f.astype(np.float64) * scale + offset), info.min, info.max)
    return q.astype(dtype).tobytes()
