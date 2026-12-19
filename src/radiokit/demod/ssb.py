"""Single-sideband (USB/LSB) demodulation by complex filtering ("filter method").

In complex baseband with the (suppressed) carrier at 0 Hz, the upper sideband occupies
``+300..+2700 Hz`` and the lower sideband ``-2700..-300 Hz``. A *complex* band-pass filter
keeps one side and rejects the mirror image; a real filter could not tell them apart. Taking
the real part of the filtered signal then yields audio:

* USB: content at ``+f`` → ``cos(2πft)``
* LSB: content at ``-f`` → also ``cos(2πft)`` (the real part mirrors negative frequencies)

Convention: ``offset_hz`` / the tuned frequency is the **suppressed-carrier (dial)
frequency**, as on an amateur transceiver. Amateur practice is LSB below 10 MHz and USB
above. A software AGC levels the output, because SSB has no carrier to normalize against.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np

from radiokit.demod.base import Demodulator, register_demodulator
from radiokit.dsp.agc import Agc
from radiokit.dsp.filters import FirFilter, design_bandpass_complex
from radiokit.dsp.types import ComplexArray, FloatArray

__all__ = ["LsbDemod", "SsbDemod", "UsbDemod"]


class SsbDemod(Demodulator):
    """SSB demodulator; use :class:`UsbDemod` or :class:`LsbDemod`.

    Args:
        low_cut_hz, high_cut_hz: Audio passband (default 300-2700 Hz).
        agc_time_s: AGC time constant.
        (Other arguments as :class:`~radiokit.demod.base.Demodulator`.)
    """

    sideband: ClassVar[str] = "usb"
    default_bandwidth = 6e3  # channel filter (±3 kHz) before the sideband filter
    default_audio_cutoff = 3e3

    def __init__(
        self,
        input_rate: float,
        audio_rate: int = 48_000,
        offset_hz: float = 0.0,
        bandwidth_hz: float | None = None,
        squelch_db: float | None = None,
        audio_cutoff_hz: float | None = None,
        low_cut_hz: float = 300.0,
        high_cut_hz: float = 2700.0,
        agc_time_s: float = 0.5,
        deemphasis_us: float | None = None,  # unused for SSB
    ) -> None:
        super().__init__(
            input_rate, audio_rate, offset_hz, bandwidth_hz, squelch_db, audio_cutoff_hz
        )
        lo, hi = (
            (low_cut_hz, high_cut_hz) if self.sideband == "usb" else (-high_cut_hz, -low_cut_hz)
        )
        self.sideband_filter = FirFilter(
            design_bandpass_complex(lo, hi, self.channel_rate, transition_hz=200.0, atten_db=60.0)
        )
        self.agc_time_s = agc_time_s
        self.agc = Agc(self.channel_rate, target=0.25, time_constant_s=agc_time_s, max_gain=1e5)

    @classmethod
    def min_channel_rate(cls, bandwidth: float) -> float:
        return max(16e3, 2.0 * bandwidth)

    def demodulate(self, channel: ComplexArray) -> FloatArray:
        side = self.sideband_filter.process(channel)
        audio = np.real(side).astype(np.float32)
        out: FloatArray = self.agc.process(audio)
        return out

    def _reset_demod(self) -> None:
        self.sideband_filter.reset()
        self.agc = Agc(
            self.channel_rate, target=0.25, time_constant_s=self.agc_time_s, max_gain=1e5
        )


@register_demodulator
class UsbDemod(SsbDemod):
    """Upper-sideband demodulator."""

    name = "usb"
    sideband = "usb"


@register_demodulator
class LsbDemod(SsbDemod):
    """Lower-sideband demodulator."""

    name = "lsb"
    sideband = "lsb"
