"""How a band is scanned: its channels, the slices it is received in, and which channel a signal
belongs to. Nothing here has a thread or touches the radio.

**Slices.** The dongle sees 2.4 MHz at a time, so a wider band is received in slices. Each channel
belongs to exactly one slice, which is why nothing is counted twice. A slice is analyzed a little
beyond its own channels, so a signal at its edge is seen whole there, and is recognized by its
neighbor as not its own. The hardware is tuned to between two channels, so the DC spike never lands
on one. If a band is narrow enough, the spike is kept out of it altogether.

**Channel spacings** come from these documents:

* Airband: 25/3 kHz. The name of an 8.33 kHz channel isn't its frequency: 118.0333 MHz is called
  118.035 (Ofcom, "Understanding 8.33 kHz transmit/receive frequencies and their specific channel
  number"). Only frequencies are used here. The 25 kHz channels are among them.
* FM broadcast: multiples of 100 kHz (Recommendation ITU-R BS.412). In the Americas every other one
  is used (47 CFR 73.201).
* 2 m amateur: 12.5 kHz (IARU Region 1 VHF Handbook). The Americas use 15 or 20 kHz, depending on
  the area, so a frequency there can be shown up to 6 kHz off; a custom range can use that spacing.
* Marine VHF: 25 kHz from 156.025 MHz (ITU Radio Regulations, Appendix 18).
* PMR446: 12.5 kHz from 446.00625 MHz (ECC Decision (15)05).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any, Literal

import numpy as np

from radiokit.analysis.detection import DetectedSignal
from radiokit.analysis.scanner import ScanSlice
from radiokit.device import TUNER_FREQ_RANGE
from radiokit.dsp.types import Float64Array
from radiokit.server.workers import IqBlock

__all__ = [
    "BANDS",
    "DEFAULT_THRESHOLD_DB",
    "MAX_THRESHOLD_DB",
    "MAX_WIDTH_HZ",
    "MIN_THRESHOLD_DB",
    "SCAN_RATE",
    "SPACINGS",
    "LookBlock",
    "ScanBand",
    "ScanMode",
    "ScanPlan",
    "Slice",
    "Sweep",
    "assign",
    "custom_band",
    "scan_options",
]

ScanMode = Literal["am", "nbfm", "wbfm"]

#: The highest rate that doesn't lose samples: the fewest slices.
SCAN_RATE = 2.4e6
#: Part of the capture that is used; the dongle's filters weaken the rest.
_USABLE_HZ = 2.0e6
#: Kept between the DC spike and a narrow band.
_CLEAR_HZ = 100e3
#: Discarded after each retune: two blocks from a dongle. Measured with an R820T: samples received
#: up to 3 ms after ``tune()`` has returned can still be of the old frequency. The first block that
#: carries the new frequency was filled partly before that, which adds up to 14 ms.
SETTLE_S = 0.025
#: Length of a look at a slice, and at a band that needs no hopping. These are 50 to 100 averages:
#: noise then stays within 3 dB of its mean.
LOOK_S = 0.054
LONG_LOOK_S = 0.109

MAX_WIDTH_HZ = 60e6
MIN_THRESHOLD_DB = 6.0
MAX_THRESHOLD_DB = 40.0
#: Far above what noise reaches (see LOOK_S), so that what is found was received.
DEFAULT_THRESHOLD_DB = 10.0

#: Spacings offered for a custom range, the usual one first.
SPACINGS: dict[ScanMode, tuple[float, ...]] = {
    "am": (25e3 / 3, 25e3),
    "nbfm": (12.5e3, 15e3, 20e3, 25e3, 6.25e3),
    "wbfm": (100e3, 200e3),
}


@dataclass(frozen=True)
class _Shape:
    """What a transmission looks like in this mode.

    Attributes:
        merge_gap_hz: Parts of the spectrum closer than this belong together. Much less than the
            distance of two channels, but more than the gaps within speech or music.
        widest_hz: Anything wider is more than one transmission, or not of this kind.
        splatter_db: What is this much weaker than a neighbor is taken for a part of it.
        nfft: FFT size.
        gain_db: Tuner gain, if the user leaves it to the tuner. Its automatic gain would need time
            after each hop, and make the levels incomparable. With 40 dB the dongle tried
            clipped up to 6% of the samples of the airband, which invents signals; with 30 dB 0.2%.
    """

    merge_gap_hz: float
    widest_hz: float
    splatter_db: float
    nfft: int
    gain_db: float


_SHAPES: dict[ScanMode, _Shape] = {
    "am": _Shape(2e3, 9e3, 25, 4096, 29.7),
    "nbfm": _Shape(3e3, 17e3, 20, 4096, 29.7),
    "wbfm": _Shape(30e3, 280e3, 20, 2048, 19.7),
}


@dataclass(frozen=True)
class ScanBand:
    """A band and its channels: ``count`` of them from ``first``, ``spacing`` apart (Hz)."""

    id: str
    name: str
    start: float
    stop: float
    first: float
    spacing: float
    count: int
    mode: ScanMode
    bandwidth_hz: float

    @property
    def shape(self) -> _Shape:
        """What to expect of a transmission."""
        return _SHAPES[self.mode]

    @property
    def distance_hz(self) -> float:
        """Transmissions are at least this far apart. FM broadcasts are wider than their raster."""
        return max(self.spacing, 200e3) if self.mode == "wbfm" else self.spacing

    @property
    def margin_hz(self) -> float:
        """How far beyond a channel to look, to see a signal in it whole."""
        return 150e3 if self.mode == "wbfm" else max(12.5e3, self.spacing)

    def freq(self, channel: int) -> float:
        """Frequency to tune to, in whole Hz."""
        return float(round(self.first + channel * self.spacing))

    def nearest(self, freq: float) -> int:
        """The channel nearest to ``freq``; it may be outside the band."""
        return round((freq - self.first) / self.spacing)

    def describe(self) -> dict[str, Any]:
        """For browsers."""
        return {
            "id": self.id,
            "name": self.name,
            "start": self.start,
            "stop": self.stop,
            "first": self.first,
            "spacing": self.spacing,
            "mode": self.mode,
            "bandwidth_hz": self.bandwidth_hz,
        }


#: Bandwidths to listen with. AM: speech, but not the carrier of the next 8.33 kHz channel.
_AM_HZ, _WBFM_HZ = 8e3, 200e3

BANDS: dict[str, ScanBand] = {
    b.id: b
    for b in (
        ScanBand("airband", "Airband", 118e6, 137e6, 118e6, 25e3 / 3, 2280, "am", _AM_HZ),
        ScanBand("fm", "FM broadcast", 87.5e6, 108e6, 87.5e6, 100e3, 206, "wbfm", _WBFM_HZ),
        ScanBand("2m", "2 m amateur", 144e6, 148e6, 144e6, 12.5e3, 321, "nbfm", 12.5e3),
        ScanBand("marine", "Marine VHF", 156e6, 162.05e6, 156.025e6, 25e3, 241, "nbfm", 16e3),
        ScanBand("pmr446", "PMR446", 446e6, 446.2e6, 446.00625e6, 12.5e3, 16, "nbfm", 12.5e3),
    )
}


def custom_band(
    start: float, stop: float, mode: ScanMode, spacing: float | None = None
) -> ScanBand:
    """A range of the user's choice. Its channels are counted from ``start``.

    Raises:
        ValueError: With a message for the user.
    """
    lo, hi = TUNER_FREQ_RANGE
    if not lo <= start < stop <= hi:
        raise ValueError(
            f"The range must go upwards and be within {lo / 1e6:g} to {hi / 1e6:g} MHz."
        )
    if stop - start > MAX_WIDTH_HZ:
        raise ValueError(f"The range can be at most {MAX_WIDTH_HZ / 1e6:g} MHz wide.")
    spacing = spacing or SPACINGS[mode][0]
    if not any(abs(spacing - s) < 1 for s in SPACINGS[mode]):
        raise ValueError("This channel spacing isn't available for this mode.")
    count = math.floor((stop - start) / spacing + 1e-6) + 1
    bandwidth = {"am": _AM_HZ, "nbfm": 16e3 if spacing >= 20e3 else 12.5e3, "wbfm": _WBFM_HZ}[mode]
    return ScanBand("custom", "Custom range", start, stop, start, spacing, count, mode, bandwidth)


def scan_options() -> dict[str, Any]:
    """What the browser can offer."""
    return {
        "bands": [b.describe() for b in BANDS.values()],
        "custom": {
            "min": TUNER_FREQ_RANGE[0],
            "max": TUNER_FREQ_RANGE[1],
            "max_width": MAX_WIDTH_HZ,
            "spacings": {mode: list(s) for mode, s in SPACINGS.items()},
        },
        "threshold_db": [MIN_THRESHOLD_DB, MAX_THRESHOLD_DB],
        "default_threshold_db": DEFAULT_THRESHOLD_DB,
    }


@dataclass(frozen=True)
class Slice:
    """Channels received together: ``first`` up to, not including, ``end``."""

    center: float
    first: int
    end: int
    #: What the slice's own channels cover, Hz.
    lower: float
    upper: float


@dataclass(frozen=True, eq=False)
class ScanPlan:
    """The slices of a band. A plan is recognized by being the same object."""

    band: ScanBand

    @cached_property
    def slices(self) -> list[Slice]:
        """As few as possible, of equal size."""
        band = self.band
        half = band.spacing / 2
        per_slice = math.floor((_USABLE_HZ - 2 * band.margin_hz) / band.spacing)
        number = math.ceil(band.count / per_slice)
        size = math.ceil(band.count / number)
        out = []
        for first in range(0, band.count, size):
            end = min(first + size, band.count)
            lower = band.first + first * band.spacing - half
            upper = lower + (end - first) * band.spacing
            center = lower + (end - first) // 2 * band.spacing
            if number == 1 and upper - lower + 2 * band.margin_hz <= _USABLE_HZ / 2 - _CLEAR_HZ:
                center = upper + band.margin_hz + _CLEAR_HZ
                if center > TUNER_FREQ_RANGE[1]:
                    center = lower - band.margin_hz - _CLEAR_HZ
            center = float(min(max(round(center), TUNER_FREQ_RANGE[0]), TUNER_FREQ_RANGE[1]))
            out.append(Slice(center, first, end, lower, upper))
        return out

    @property
    def continuous(self) -> bool:
        """The band fits into one slice, so it is watched all the time."""
        return len(self.slices) == 1

    @property
    def look_s(self) -> float:
        """Length of a look, seconds."""
        return LONG_LOOK_S if self.continuous else LOOK_S


@dataclass(frozen=True, kw_only=True)
class LookBlock(IqBlock):
    """A block that belongs to a look: ``part`` of ``parts``, at slice number ``where``."""

    plan: ScanPlan
    where: int
    part: int
    parts: int


class Sweep:
    """Decides which blocks to use, and when to tune where. For the engine's thread only.

    It counts samples, not time, so it doesn't matter how late blocks are handled.
    """

    def __init__(self, plan: ScanPlan, sample_rate: float = SCAN_RATE) -> None:
        self.plan = plan
        self._rate = sample_rate
        self._at = 0
        self._part = 0
        self._parts = 1
        self._settling = math.ceil(SETTLE_S * sample_rate)
        self._expected: int | None = None

    @property
    def center(self) -> float:
        """Where the hardware should be."""
        return self.plan.slices[self._at].center

    def take(self, block: IqBlock) -> LookBlock | None:
        """The block if it belongs to a look, else ``None``.

        When this completes the look, :attr:`center` moves on to the next slice.
        """
        if block.center_freq != self.center:
            return None  # was still in the queue
        if self._settling > 0:
            self._settling -= block.samples.size
            return None
        if self._part == 0:
            self._parts = max(1, round(self.plan.look_s * self._rate / block.samples.size))
        elif block.sample_index != self._expected:
            self._part = 0  # samples are missing: look again
        self._expected = block.end_index
        look = LookBlock(
            block.samples,
            block.sample_index,
            block.center_freq,
            block.sample_rate,
            block.epoch,
            block.muted,
            plan=self.plan,
            where=self._at,
            part=self._part,
            parts=self._parts,
        )
        self._part += 1
        if self._part == self._parts:
            self._part = 0
            if not self.plan.continuous:
                self._at = (self._at + 1) % len(self.plan.slices)
                self._settling = math.ceil(SETTLE_S * self._rate)
        return look


def _power(db: Float64Array) -> Float64Array:
    out: Float64Array = 10 ** (db / 10)
    return out


def _estimate(part: ScanSlice, s: DetectedSignal, mode: ScanMode) -> float:
    """Where the carrier is. AM has one. The mean frequency of FM is that of its carrier."""
    if mode == "am":
        return s.freq_hz
    inside = (part.freqs >= s.lower_hz) & (part.freqs <= s.upper_hz)
    return float(np.average(part.freqs[inside], weights=_power(part.power_db[inside])))


def _separate(part: ScanSlice, s: DetectedSignal, band: ScanBand) -> list[tuple[float, int]]:
    """Channels with a signal of their own within one that is too wide to be a single one.

    Each stands out against both borders to the next. If none does, it is something wide, such as
    digital radio, which is reported once.
    """

    def mean(low: float, high: float) -> float:
        i, j = np.searchsorted(part.freqs, (low, high))
        return float(_power(part.power_db[i : max(j, i + 1)]).mean())

    d = band.distance_hz
    out = []
    for k in range(band.nearest(s.lower_hz), band.nearest(s.upper_hz) + 1):
        f = band.first + k * band.spacing
        if not (part.freqs[0] <= f - 0.6 * d and f + 0.6 * d <= part.freqs[-1]):
            continue
        core = mean(f - d / 5, f + d / 5)
        if core > 4 * max(mean(f - 0.6 * d, f - 0.4 * d), mean(f + 0.4 * d, f + 0.6 * d)):
            i, j = np.searchsorted(part.freqs, (f - d / 2, f + d / 2))
            out.append((float(np.max(part.power_db[i:j])), k))
    if out:
        return out
    if part.freqs[0] > band.start and s.lower_hz < part.freqs[0] + band.shape.merge_gap_hz:
        return []  # it begins in the slice before, and is counted there
    return [(s.peak_db, band.nearest(s.center_hz))]


def assign(part: ScanSlice, signals: Sequence[DetectedSignal], band: ScanBand) -> dict[int, float]:
    """Channels in use and their levels (dBFS). One transmission gives one channel.

    The result includes channels beyond the slice's own, which are up to the next slice.
    """
    found: list[tuple[float, int]] = []
    for s in signals:
        if s.bandwidth_hz <= band.shape.widest_hz:
            found.append((s.peak_db, band.nearest(_estimate(part, s, band.mode))))
        else:
            found += _separate(part, s, band)
    out: dict[int, float] = {}
    for level, k in sorted(found, reverse=True):  # the strongest first

        def belongs(other: int, k: int = k, level: float = level) -> bool:
            """Whether this is only an outlying part of the signal in ``other``."""
            away = abs(other - k) * band.spacing
            if away < band.distance_hz - 1:
                return True
            return away < 2.5 * band.distance_hz and level < out[other] - band.shape.splatter_db

        if not any(belongs(other) for other in out):
            out[k] = level
    return out
