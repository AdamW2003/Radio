"""Where sensors transmit, and how one of these bands is taken out of what the dongle receives.

**Beside the band, then filtered.** Many sensors transmit exactly in the middle of their band, where
the dongle has its DC spike. rtl_433 also looks at the strength of everything it is given, so noise
from elsewhere hides weak signals. So the hardware is tuned to one side, and rtl_433 gets only the
band, shifted to the middle. With simulated signals that finds sensors about 8 dB weaker than
giving it 1.024 MS/s or 250 kS/s as they come from the dongle.
"""

from __future__ import annotations

from dataclasses import dataclass

from radiokit.dsp.dc import DcBlocker
from radiokit.dsp.mixer import Nco
from radiokit.dsp.resample import Decimator, choose_decimation
from radiokit.dsp.types import ComplexArray

__all__ = ["BANDS", "GAIN_DB", "OFFSET_HZ", "RATE", "Band", "Channel", "covers", "custom_band"]

#: Sample rate of the dongle.
RATE = 1.024e6
#: How far beside the band the dongle is tuned. The wider bands still fit in, clear of the spike.
OFFSET_HZ = 250e3
#: As in the ``ism_433`` preset. Automatic gain would follow each short transmission too late.
GAIN_DB = 40.0

#: rtl_433 is given at least this rate. 250 kS/s is what its decoders are made for.
_NARROW = 250e3
_WIDE = 500e3
#: What has to be received to each side of a band's middle for it to be of use.
_NEEDED_HZ = 75e3


@dataclass(frozen=True)
class Band:
    """A place where sensors transmit.

    Attributes:
        id: For commands and settings.
        freq: Its middle, in Hz.
        name, where: For the user.
        min_rate: Least sample rate for rtl_433. Where signals are wider and spread out it is more.
    """

    id: str
    freq: float
    name: str
    where: str
    min_rate: float = _NARROW

    @property
    def center(self) -> float:
        """Where to tune the dongle."""
        return self.freq + OFFSET_HZ


BANDS: dict[str, Band] = {
    band.id: band
    for band in (
        Band("433", 433.92e6, "433.92 MHz", "UK and Europe, with most car tyres there"),
        Band("868", 868.3e6, "868 MHz", "Europe", _WIDE),
        Band("315", 315e6, "315 MHz", "North America, with many car tyres there"),
        Band("915", 915e6, "915 MHz", "North America", _WIDE),
    )
}


def custom_band(freq: float) -> Band:
    """A band around a frequency of the user's choice."""
    return Band("custom", freq, f"{freq / 1e6:.10g} MHz", "your choice")


def covers(band: Band, center_freq: float, sample_rate: float) -> bool:
    """Whether enough of ``band`` is received."""
    return abs(band.freq - center_freq) + _NEEDED_HZ <= sample_rate / 2


class Channel:
    """Takes a band out of what is received around ``center_freq``.

    Attributes:
        rate: Sample rate of the result, whose middle is the band's.
    """

    def __init__(self, band: Band, center_freq: float, sample_rate: float) -> None:
        if not covers(band, center_freq, sample_rate):
            raise ValueError(f"{band.name} is outside the band received")
        shift = center_freq - band.freq
        factor = choose_decimation(sample_rate, min(band.min_rate, sample_rate))
        self.rate = sample_rate / factor
        # The spike can't be avoided in a recording that was made right on the band.
        self._blocker = DcBlocker(sample_rate) if abs(shift) < self.rate / 2 else None
        self._nco = Nco(shift, sample_rate)
        self._decimator = Decimator(factor) if factor > 1 else None

    def process(self, iq: ComplexArray) -> ComplexArray:
        """The band in the next samples. Blocks can have any size."""
        if self._blocker is not None:
            iq = self._blocker.process(iq)
        iq = self._nco.process(iq)
        if self._decimator is not None:
            iq = self._decimator.process(iq)
        return iq
