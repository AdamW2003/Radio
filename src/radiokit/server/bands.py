"""Bands offered by the scanner, and how each is divided into tuning steps.

Sources of the channel plans:

* **Airband:** 8.33 kHz means 25/3 kHz. Each 25 kHz step holds three carriers, at +0, +8.33 and
  +16.67 kHz, whose *names* are not their frequencies: 118.010 is 118.0083 MHz (UK CAA, CAP 1573;
  ICAO Annex 10, Volume V). Channels 25 kHz apart are on the same grid.
* **FM broadcast:** carriers are multiples of 100 kHz (Recommendation ITU-R BS.412).
* **2 m amateur:** 12.5 kHz in IARU Region 1, elsewhere mostly multiples of 5 kHz, such as
  146.52 MHz (ARRL band plan). No single grid has all of them, so it is finer than the channels.
* **Marine VHF:** 25 kHz (ITU Radio Regulations, Appendix 18).
* **PMR446:** 12.5 kHz, the lowest carrier at 446.00625 MHz (ECC/DEC/(15)05).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from radiokit.device import TUNER_FREQ_RANGE

__all__ = [
    "BANDS",
    "CUSTOM_MAX_HZ",
    "CUSTOM_MIN_HZ",
    "MAX_THRESHOLD_DB",
    "MIN_THRESHOLD_DB",
    "SCAN_RATE",
    "Band",
    "ScanPlan",
    "ScanSettings",
    "Slice",
    "band_options",
    "make_band",
    "make_plan",
]

ScanMode = Literal["am", "nbfm", "wbfm"]

SCAN_RATE = 2.4e6
#: Most that one tuning step contributes. The filters weaken the edges of the captured band.
_MAX_STEP_HZ = 0.8 * SCAN_RATE
#: Seen beyond the step on each side, so that a signal at its edge is seen whole.
_MARGIN_HZ = 0.05 * SCAN_RATE
#: Bands up to this width fit beside the DC spike.
_BESIDE_HZ = 0.7e6
_BESIDE_CLEARANCE_HZ = 150e3

CUSTOM_MIN_HZ = 25e3
CUSTOM_MAX_HZ = 60e6
#: With less than this, noise alone would now and then be taken for a signal.
MIN_THRESHOLD_DB = 6.0
MAX_THRESHOLD_DB = 40.0


@dataclass(frozen=True)
class Band:
    """A frequency range and what is known about the signals in it.

    Attributes:
        id, label: For the program and for people.
        start_hz, stop_hz: Channels from here to here, both included.
        raster_hz, first_hz: Carriers are at ``first_hz`` plus multiples of ``raster_hz``.
        spacing_hz: Distance between neighboring channels. Larger than the raster where the raster
            covers several channel plans.
        mode, bandwidth_hz: How to listen.
        step_hz: Tuning step to offer then.
        gain_db: Tuner gain to scan with. More than this overloads the dongle near an FM
            transmitter, and an overloaded dongle hears signals that do not exist.
        nfft: FFT size: several bins per channel, but as many averages as possible.
        merge_gap_hz: Parts of a signal closer than this belong together.
        floor_quantile: See :func:`radiokit.analysis.slice_spectrum`.
    """

    id: str
    label: str
    start_hz: float
    stop_hz: float
    raster_hz: float
    first_hz: float
    spacing_hz: float
    mode: ScanMode
    bandwidth_hz: float
    step_hz: float
    gain_db: float = 30.0
    nfft: int = 4096
    merge_gap_hz: float = 3e3
    floor_quantile: float = 0.5

    def channel(self, freq: float) -> int:
        """Number of the nearest channel."""
        return round((freq - self.first_hz) / self.raster_hz)

    def carrier(self, channel: int) -> float:
        """The frequency to tune to, Hz."""
        return self.first_hz + channel * self.raster_hz


_AIR = 25e3 / 3
_BROADCAST: dict[str, Any] = {
    "raster_hz": 100e3, "spacing_hz": 200e3, "mode": "wbfm", "bandwidth_hz": 200e3,
    "step_hz": 100e3, "gain_db": 20.0, "nfft": 1024, "merge_gap_hz": 50e3, "floor_quantile": 0.2,
}  # fmt: skip

BANDS: dict[str, Band] = {
    b.id: b
    for b in (
        Band("airband", "Airband", 118e6, 137e6, _AIR, 118e6, _AIR, "am", 8e3, _AIR),
        Band("fm", "FM broadcast", 87.5e6, 108e6, first_hz=87.5e6, **_BROADCAST),
        Band("2m", "2 m amateur", 144e6, 148e6, 2.5e3, 144e6, 12.5e3, "nbfm", 12.5e3, 12.5e3),
        Band("marine", "Marine VHF", 156e6, 162.05e6, 25e3, 156e6, 25e3, "nbfm", 16e3, 25e3,
             merge_gap_hz=5e3),
        Band("pmr446", "PMR446", 446e6, 446.2e6, 12.5e3, 446.00625e6, 12.5e3, "nbfm", 12.5e3,
             6.25e3),
    )
}  # fmt: skip


class ScanSettings(BaseModel):
    """What to scan. ``start_hz``, ``stop_hz`` and ``mode`` go with the band ``custom`` only."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    band: Literal["airband", "fm", "2m", "marine", "pmr446", "custom"]
    threshold_db: float = Field(default=10.0, ge=MIN_THRESHOLD_DB, le=MAX_THRESHOLD_DB)
    start_hz: float | None = None
    stop_hz: float | None = None
    mode: ScanMode | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        custom = (self.start_hz, self.stop_hz, self.mode)
        if self.band != "custom":
            if custom != (None, None, None):
                raise ValueError("start, stop and mode are only for a custom range")
            return self
        start, stop, mode = custom
        if start is None or stop is None or mode is None:
            raise ValueError("a custom range needs start, stop and mode")
        lo, hi = TUNER_FREQ_RANGE
        if not lo <= start < stop <= hi:
            raise ValueError(f"the range must lie within {lo / 1e6:g}-{hi / 1e6:g} MHz")
        if not CUSTOM_MIN_HZ <= stop - start <= CUSTOM_MAX_HZ:
            raise ValueError(
                f"the range must be {CUSTOM_MIN_HZ / 1e3:g} kHz to {CUSTOM_MAX_HZ / 1e6:g} MHz wide"
            )
        return self


def make_band(settings: ScanSettings) -> Band:
    """The band that is meant.

    The channel plan of a custom range is unknown, so its grid contains the usual ones.
    """
    if settings.band != "custom":
        return BANDS[settings.band]
    start, stop, mode = settings.start_hz, settings.stop_hz, settings.mode
    assert start is not None and stop is not None and mode is not None
    name = ("custom", "Custom range", start, stop)
    if mode == "wbfm":
        return Band(*name, first_hz=math.ceil(start / 100e3) * 100e3, **_BROADCAST)
    if mode == "nbfm":  # has the multiples of 5, 6.25, 12.5, 15, 20 and 25 kHz
        return Band(*name, 1250.0, _first(start, 1250.0), 12.5e3, "nbfm", 12.5e3, 12.5e3)
    air = BANDS["airband"]
    if start >= air.start_hz and stop <= air.stop_hz:
        # (Counted from 118 MHz: multiples of 25/3 kHz can't be written down exactly.)
        return Band(*name, _AIR, air.start_hz, _AIR, "am", 8e3, _AIR)
    return Band(*name, 5e3, _first(start, 5e3), _AIR, "am", 8e3, 5e3)


def _first(start: float, raster: float) -> float:
    return math.ceil(start / raster) * raster


@dataclass(frozen=True)
class Slice:
    """One tuning step: where the tuner goes, and which channels it is responsible for."""

    center_hz: float
    lower_hz: float
    #: Belongs to the next slice, so that no channel is looked at twice.
    upper_hz: float


@dataclass(frozen=True)
class ScanPlan:
    """A band divided into slices. With only one, the radio stays there."""

    band: Band
    slices: tuple[Slice, ...]
    #: How much of the spectrum around each center is used.
    width_hz: float

    @property
    def continuous(self) -> bool:
        return len(self.slices) == 1


def make_plan(band: Band) -> ScanPlan:
    """Choose the tuning steps for a band.

    The DC spike is in the middle of what is captured. It is put between two channels or, if the
    band is narrow enough, outside the band.
    """
    span = band.stop_hz - band.start_hz
    # The upper end is included, so that the last slice has to go a little further.
    end = band.stop_hz + band.raster_hz / 2
    if span <= _BESIDE_HZ:
        center = band.stop_hz + _BESIDE_CLEARANCE_HZ
        if center > TUNER_FREQ_RANGE[1]:
            center = band.start_hz - _BESIDE_CLEARANCE_HZ
        width = 2 * (span + _BESIDE_CLEARANCE_HZ + _MARGIN_HZ)
        return ScanPlan(band, (Slice(center, band.start_hz - band.raster_hz / 2, end),), width)
    count = math.ceil(span / _MAX_STEP_HZ - 1e-9)
    step = span / count
    slices = tuple(
        Slice(
            _between_channels(band, band.start_hz + (k + 0.5) * step),
            band.start_hz + k * step if k else band.start_hz - band.raster_hz / 2,
            band.start_hz + (k + 1) * step if k < count - 1 else end,
        )
        for k in range(count)
    )
    return ScanPlan(band, slices, step + 2 * _MARGIN_HZ)


def _between_channels(band: Band, freq: float) -> float:
    if band.mode == "wbfm":
        return freq  # so wide that the few bins lost at the spike don't matter
    if band.raster_hz < 5e3:
        # 2.5 kHz above a multiple of 25 kHz is as far as one can get from the usual channels.
        return round(freq / 25e3) * 25e3 + 2.5e3
    return band.carrier(math.floor((freq - band.first_hz) / band.raster_hz)) + band.raster_hz / 2


def band_options() -> dict[str, Any]:
    """What the browser needs to offer the bands."""
    return {
        "bands": [
            {
                "id": b.id,
                "label": b.label,
                "start_hz": b.start_hz,
                "stop_hz": b.stop_hz,
                "mode": b.mode,
            }
            for b in BANDS.values()
        ],
        "custom": {
            "lowest_hz": TUNER_FREQ_RANGE[0],
            "highest_hz": TUNER_FREQ_RANGE[1],
            "min_width_hz": CUSTOM_MIN_HZ,
            "max_width_hz": CUSTOM_MAX_HZ,
        },
        "threshold_db": [MIN_THRESHOLD_DB, MAX_THRESHOLD_DB],
    }
