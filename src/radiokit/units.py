"""Human-friendly parsing and formatting of frequencies, rates and durations.

Examples:
    >>> parse_freq("100.1M")
    100100000.0
    >>> parse_freq("1090MHz")
    1090000000.0
    >>> parse_freq("433.92e6")
    433920000.0
    >>> parse_duration("1m30s")
    90.0
"""

from __future__ import annotations

import math
import re

__all__ = ["format_duration", "format_freq", "parse_duration", "parse_freq", "parse_rate"]

_FREQ_RE = re.compile(
    r"^\s*(?P<num>[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?)\s*(?P<unit>[a-zA-Z]*)\s*$"
)
_FREQ_UNITS = {
    "": 1.0,
    "hz": 1.0,
    "k": 1e3,
    "khz": 1e3,
    "m": 1e6,
    "mhz": 1e6,
    "g": 1e9,
    "ghz": 1e9,
    # sample-rate spellings
    "s": 1.0,
    "sps": 1.0,
    "ks": 1e3,
    "ksps": 1e3,
    "ms": 1e6,
    "msps": 1e6,
}


def parse_freq(value: str | float | int) -> float:
    """Parse a frequency such as ``100.1M``, ``433.92e6``, ``1090MHz`` or ``500k`` into Hz.

    Units are case-insensitive: ``k``/``kHz``, ``M``/``MHz``, ``G``/``GHz``. A bare number is Hz.

    Raises:
        ValueError: If the string cannot be parsed.
    """
    if isinstance(value, int | float):
        return float(value)
    match = _FREQ_RE.match(value)
    if not match:
        raise ValueError(f"cannot parse frequency {value!r} (try e.g. 100.1M, 433.92e6, 1090MHz)")
    unit = match["unit"].lower()
    if unit not in _FREQ_UNITS:
        raise ValueError(f"unknown frequency unit {match['unit']!r} in {value!r}")
    return float(match["num"]) * _FREQ_UNITS[unit]


def parse_rate(value: str | float | int) -> float:
    """Parse a sample rate such as ``2.4M``, ``2.048MS/s``, ``250k`` into samples/second."""
    if isinstance(value, str):
        value = value.replace("/s", "").replace("/S", "")
    return parse_freq(value)


_DUR_PART = re.compile(r"(\d+(?:\.\d*)?|\.\d+)\s*(ms|us|µs|h|m|s)?", re.IGNORECASE)
_DUR_UNITS = {"us": 1e-6, "µs": 1e-6, "ms": 1e-3, "s": 1.0, "m": 60.0, "h": 3600.0, None: 1.0}


def parse_duration(value: str | float | int) -> float:
    """Parse a duration such as ``10s``, ``500ms``, ``1m30s``, ``2h`` or ``2.5`` (seconds).

    Raises:
        ValueError: If the string cannot be parsed or is negative.
    """
    if isinstance(value, int | float):
        if value < 0:
            raise ValueError("duration must be non-negative")
        return float(value)
    text = value.strip().replace(" ", "")
    if not text:
        raise ValueError("empty duration")
    pos = 0
    total = 0.0
    while pos < len(text):
        m = _DUR_PART.match(text, pos)
        if not m or m.end() == pos:
            raise ValueError(f"cannot parse duration {value!r} (try e.g. 10s, 500ms, 1m30s)")
        unit = m.group(2).lower() if m.group(2) else None
        total += float(m.group(1)) * _DUR_UNITS[unit]
        pos = m.end()
    return total


def format_freq(hz: float, precision: int = 6) -> str:
    """Format a frequency with an SI prefix, e.g. ``100.1 MHz``."""
    a = abs(hz)
    for scale, unit in ((1e9, "GHz"), (1e6, "MHz"), (1e3, "kHz")):
        if a >= scale:
            return f"{hz / scale:.{precision}g} {unit}"
    return f"{hz:.{precision}g} Hz"


def format_duration(seconds: float) -> str:
    """Format seconds as e.g. ``1m 30.0s`` or ``250 ms``."""
    if not math.isfinite(seconds):
        return "∞"
    if seconds < 1:
        return f"{seconds * 1e3:.0f} ms"
    if seconds < 60:
        return f"{seconds:.1f} s"
    m, s = divmod(seconds, 60)
    if m < 60:
        return f"{int(m)}m {s:.1f}s"
    h, m = divmod(m, 60)
    return f"{int(h)}h {int(m)}m {s:.0f}s"
