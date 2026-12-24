"""SSTV mode definitions, the VIS code and color conversion.

Everything here follows JL Barber (N7CXI), *Proposal for SSTV Mode Specifications*, presented
at the Dayton SSTV forum, 20 May 2000 (the "Dayton paper"), whose PD figures come from the
mode's author, Don Rotier, and Robot figures from the Robot 1200C firmware:
https://www.darc.de/fileadmin/filemounts/distrikte/q/ortsverbaende/01/images/SSTV/Dayton_Paper.pdf

**Signal.** A picture is sent as an audio tone whose frequency is the brightness: 1500 Hz is 0
and 2300 Hz is 255. Every line starts with a sync pulse at 1200 Hz.

**Calibration header.** 300 ms at 1900 Hz, 10 ms at 1200 Hz, 300 ms at 1900 Hz, then the VIS
code: ten 30 ms elements, namely a start bit (1200 Hz), seven data bits, least significant first
(1100 Hz = 1, 1300 Hz = 0), a bit for even parity, and a stop bit (1200 Hz). The first line
begins right after the stop bit.

**PD modes** send lines in pairs: sync 20 ms, porch 2.08 ms (1500 Hz), then the scans Y of the
first line, R-Y and B-Y averaged over both lines, and Y of the second line. All four scans have
the same length: 121.6 ms in PD120, 183.04 ms in PD180. 248 pairs make 126.1 s and 187.1 s.

**Robot 36** sends sync 9 ms, porch 3 ms (1500 Hz), Y 88 ms, separator 4.5 ms, porch 1.5 ms
(1900 Hz) and one color scan of 44 ms. Even lines have a 1500 Hz separator and carry R-Y; odd
lines have a 2300 Hz separator and carry B-Y. Each is averaged over the two lines. 240 lines
of 150 ms make 36 s.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from radiokit.dsp.types import Float64Array

__all__ = [
    "BIT_ONE_HZ",
    "BIT_ZERO_HZ",
    "BLACK_HZ",
    "HEADER",
    "LEADER_HZ",
    "MODES",
    "ODD_SEPARATOR_HZ",
    "SYNC_HZ",
    "VIS_BIT_S",
    "WHITE_HZ",
    "Scan",
    "SstvMode",
    "find_mode",
    "level_to_hz",
    "rgb_to_ycc",
    "vis_bits",
    "ycc_to_rgb",
]

Image = NDArray[np.uint8]

SYNC_HZ = 1200.0
BLACK_HZ = 1500.0
WHITE_HZ = 2300.0
LEADER_HZ = 1900.0
#: Separator that marks an odd line in Robot 36 (even lines use ``BLACK_HZ``).
ODD_SEPARATOR_HZ = 2300.0

VIS_BIT_S = 0.030
BIT_ONE_HZ = 1100.0
BIT_ZERO_HZ = 1300.0
#: What precedes the VIS start bit: (seconds, Hz).
HEADER = ((0.300, LEADER_HZ), (0.010, SYNC_HZ), (0.300, LEADER_HZ))


@dataclass(frozen=True)
class Scan:
    """One scan within a sync period: ``channel`` is ``y0``, ``y1``, ``ry``, ``by`` or ``c``.

    ``c`` is R-Y or B-Y, depending on the line (Robot 36).
    """

    channel: str
    start_s: float
    duration_s: float


@dataclass(frozen=True)
class SstvMode:
    """Geometry and timing of a mode.

    Attributes:
        name: Identifier, e.g. ``pd120``.
        label: Name to show.
        vis: VIS code.
        width, height: Picture size.
        sync_s, porch_s: Length of the sync pulse and of the 1500 Hz porch after it.
        lines_per_sync: Picture lines sent per sync pulse.
        period_s: Time from one sync pulse to the next.
        scans: The scans, with start times counted from the start of the sync pulse.
        separator: Start and length of the separator pulse, if the mode has one.
    """

    name: str
    label: str
    vis: int
    width: int
    height: int
    sync_s: float
    porch_s: float
    lines_per_sync: int
    period_s: float
    scans: tuple[Scan, ...]
    separator: tuple[float, float] | None = None

    @property
    def periods(self) -> int:
        """Sync pulses per picture."""
        return self.height // self.lines_per_sync

    @property
    def duration_s(self) -> float:
        """Length of the picture without the calibration header."""
        return self.periods * self.period_s


def _pd(name: str, vis: int, width: int, height: int, scan_s: float) -> SstvMode:
    sync, porch = 0.020, 0.00208
    start = sync + porch
    scans = tuple(
        Scan(c, start + i * scan_s, scan_s) for i, c in enumerate(("y0", "ry", "by", "y1"))
    )
    period = start + 4 * scan_s
    return SstvMode(name, name.upper(), vis, width, height, sync, porch, 2, period, scans)


MODES: dict[str, SstvMode] = {
    m.name: m
    for m in (
        _pd("pd120", 95, 640, 496, 0.12160),
        _pd("pd180", 96, 640, 496, 0.18304),
        SstvMode(
            name="robot36",
            label="Robot 36",
            vis=8,
            width=320,
            height=240,
            sync_s=0.009,
            porch_s=0.003,
            lines_per_sync=1,
            period_s=0.150,
            scans=(Scan("y0", 0.012, 0.088), Scan("c", 0.106, 0.044)),
            separator=(0.100, 0.0045),
        ),
    )
}


def find_mode(name: str) -> SstvMode:
    """Look up a mode by name, ignoring case, spaces and hyphens.

    Raises:
        ValueError: Unknown mode; lists the known ones.
    """
    key = name.lower().replace(" ", "").replace("-", "").replace("_", "")
    try:
        return MODES[key]
    except KeyError:
        raise ValueError(f"unknown SSTV mode {name!r}; choose {', '.join(MODES)}") from None


def vis_bits(code: int) -> list[int]:
    """The seven data bits, least significant first, and the even parity bit."""
    bits = [code >> i & 1 for i in range(7)]
    return [*bits, sum(bits) % 2]


def level_to_hz(level: Any) -> Any:
    """Tone for a level 0-255 (Dayton paper, appendix A: ``1500 + 3.1372549 * v``)."""
    return BLACK_HZ + (WHITE_HZ - BLACK_HZ) / 255.0 * level


# Dayton paper, appendix B (the factor .003906 is 1/256). These are the ITU-R BT.601
# equations: Y spans 16-235 and R-Y, B-Y span 16-240 around 128.
_TO_YCC = np.array(
    [[65.738, 129.057, 25.064], [112.439, -94.154, -18.285], [-37.945, -74.494, 112.439]]
) / 256.0  # fmt: skip
_TO_RGB = np.array(
    [[298.082, 408.583, 0.0], [298.082, -208.120, -100.291], [298.082, 0.0, 516.411]]
) / 256.0  # fmt: skip
_OFFSET = np.array([16.0, 128.0, 128.0])


def rgb_to_ycc(rgb: NDArray[Any]) -> Float64Array:
    """Convert ``(..., 3)`` RGB (0-255) to ``(Y, R-Y, B-Y)`` on the same scale."""
    out: Float64Array = np.asarray(rgb, np.float64) @ _TO_YCC.T + _OFFSET
    return out


def ycc_to_rgb(ycc: NDArray[Any]) -> Image:
    """Convert ``(..., 3)`` ``(Y, R-Y, B-Y)`` to 8-bit RGB."""
    rgb = (np.asarray(ycc, np.float64) - _OFFSET) @ _TO_RGB.T
    return np.asarray(np.clip(np.rint(rgb), 0, 255), np.uint8)
