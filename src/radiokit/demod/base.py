"""Demodulator base class, channelizer and registry.

Every demodulator follows the same three steps::

    IQ @ fs ──► Channelizer ──► demodulate ──► audio resampler ──► audio @ 48 kHz
               (shift + LPF      (FM/AM/SSB     (squelch, audio-band
                + decimate)       specific)      LPF + rational L/M)

**Why channelize first?** The demodulators are non-linear. An FM discriminator fed the whole
2.4 MHz capture would respond to every station and all the noise in it. Low-pass filtering to
the channel bandwidth and decimating first isolates the wanted signal and cuts the CPU cost by
the decimation factor.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar

import numpy as np

from radiokit.dsp.mixer import Nco
from radiokit.dsp.power import power_dbfs
from radiokit.dsp.resample import Decimator, Resampler, choose_decimation
from radiokit.dsp.squelch import Squelch
from radiokit.dsp.types import ComplexArray, FloatArray

__all__ = [
    "DEMODULATORS",
    "Channelizer",
    "Demodulator",
    "make_demodulator",
    "register_demodulator",
]


class Channelizer:
    """Shift a channel to 0 Hz, low-pass it to ``±bandwidth/2`` and decimate.

    Args:
        input_rate: Input sample rate.
        offset_hz: Where the channel sits relative to the stream center.
        bandwidth_hz: Two-sided channel bandwidth to keep.
        min_rate: The output rate will be the largest ``input_rate / M`` that is ≥ this.
    """

    def __init__(
        self, input_rate: float, offset_hz: float, bandwidth_hz: float, min_rate: float
    ) -> None:
        self.input_rate = input_rate
        self.bandwidth_hz = bandwidth_hz
        self._check_offset(offset_hz)
        self.factor = choose_decimation(input_rate, min_rate)
        self.output_rate = input_rate / self.factor
        self.nco = Nco(-offset_hz, input_rate)
        half_bw = bandwidth_hz / 2
        self.decimator: Decimator | None
        if self.factor == 1 and half_bw >= 0.8 * input_rate / 2:
            self.decimator = None  # channel ≈ whole band: nothing to filter
        else:
            self.decimator = Decimator(
                self.factor, cutoff_hz=min(half_bw, 0.45 * self.output_rate), rate_in=input_rate
            )

    def _check_offset(self, offset_hz: float) -> None:
        if abs(offset_hz) + self.bandwidth_hz / 2 > self.input_rate / 2:
            raise ValueError(
                f"channel at {offset_hz / 1e3:+.1f} kHz with {self.bandwidth_hz / 1e3:.1f} kHz "
                f"bandwidth does not fit in ±{self.input_rate / 2e3:.1f} kHz"
            )

    @property
    def offset_hz(self) -> float:
        """Where the channel sits relative to the stream center."""
        return -self.nco.shift_hz

    def retune(self, offset_hz: float) -> None:
        """Move to another offset, effective from the next block.

        Phase and filter state carry on, so there is no click and nothing to rebuild.

        Raises:
            ValueError: If the channel would not fit in the input band.
        """
        self._check_offset(offset_hz)
        self.nco.shift_hz = -float(offset_hz)

    def process(self, iq: ComplexArray) -> ComplexArray:
        """Channelize one block (output has ~``len(iq) / factor`` samples)."""
        x = self.nco.process(iq)
        if self.decimator is None:
            return x
        y: ComplexArray = self.decimator.process(x)
        return y

    def reset(self) -> None:
        """Reset oscillator and filter state."""
        self.nco.reset()
        if self.decimator is not None:
            self.decimator.reset()


class Demodulator(ABC):
    """Base class: IQ blocks in, ``float32`` audio blocks out (stateful, chunk-seamless).

    Args:
        input_rate: IQ sample rate (Hz).
        audio_rate: Desired audio rate (the exact achieved rate is :attr:`output_rate`).
        offset_hz: Signal position relative to the stream center frequency.
        bandwidth_hz: Channel bandwidth (two-sided); defaults to :attr:`default_bandwidth`.
        squelch_db: If set, the audio is silent while the channel power is below this (dBFS).
            Can be changed later through :attr:`squelch`.
    """

    #: Registry key, e.g. ``"wbfm"``.
    name: ClassVar[str] = ""
    #: Default two-sided channel bandwidth (Hz).
    default_bandwidth: ClassVar[float] = 10e3
    #: Default audio low-pass cutoff (Hz).
    default_audio_cutoff: ClassVar[float] = 5e3

    def __init__(
        self,
        input_rate: float,
        audio_rate: int = 48_000,
        offset_hz: float = 0.0,
        bandwidth_hz: float | None = None,
        squelch_db: float | None = None,
        audio_cutoff_hz: float | None = None,
    ) -> None:
        self.input_rate = float(input_rate)
        self.bandwidth = float(bandwidth_hz or self.default_bandwidth)
        self.channel = Channelizer(
            input_rate, offset_hz, self.bandwidth, self.min_channel_rate(self.bandwidth)
        )
        self.channel_rate = self.channel.output_rate
        cutoff = min(audio_cutoff_hz or self.default_audio_cutoff, 0.45 * audio_rate)
        cutoff = min(cutoff, 0.45 * self.channel_rate)
        self.audio_resampler = Resampler.for_rates(self.channel_rate, audio_rate, cutoff_hz=cutoff)
        self.output_rate = float(self.channel_rate * self.audio_resampler.ratio)
        self.squelch = Squelch(self.channel_rate, squelch_db)
        #: Mean power (dBFS) in the channel during the last block.
        self.channel_power_db = float("-inf")

    @property
    def squelched(self) -> bool:
        """Whether the squelch was closed at the end of the last block."""
        return not self.squelch.is_open

    def retune(self, offset_hz: float) -> None:
        """Listen at another offset without a click (see :meth:`Channelizer.retune`)."""
        moved = abs(offset_hz - self.channel.offset_hz)
        self.channel.retune(offset_hz)
        if moved > self.bandwidth / 2:
            self._on_new_signal()

    @classmethod
    def min_channel_rate(cls, bandwidth: float) -> float:
        """Lowest acceptable channel sample rate for a given bandwidth (≥ 1.2 × bandwidth)."""
        return max(32e3, 2.4 * bandwidth)

    @abstractmethod
    def demodulate(self, channel: ComplexArray) -> FloatArray:
        """Demodulate channel-rate IQ to channel-rate audio (stateful)."""

    def process(self, iq: ComplexArray) -> FloatArray:
        """Demodulate one block of IQ to audio at :attr:`output_rate`."""
        ch = self.channel.process(iq)
        if ch.size == 0:
            return np.zeros(0, dtype=np.float32)
        self.channel_power_db = power_dbfs(ch)
        gated = self.squelch.process(ch, self.demodulate(ch))
        audio: FloatArray = self.audio_resampler.process(gated)
        return audio.astype(np.float32, copy=False)

    def reset(self) -> None:
        """Reset all internal state."""
        self.channel.reset()
        self.audio_resampler.reset()
        self.squelch.reset()
        self._reset_demod()

    def _reset_demod(self) -> None:  # noqa: B027 - optional hook, not abstract
        """Reset demodulator-specific state (override in subclasses)."""

    def _on_new_signal(self) -> None:  # noqa: B027 - optional hook, not abstract
        """Called when retuned to a different signal, e.g. to let an AGC adapt at once."""


#: Registered demodulators by name.
DEMODULATORS: dict[str, type[Demodulator]] = {}


def register_demodulator(cls: type[Demodulator]) -> type[Demodulator]:
    """Class decorator adding a demodulator to :data:`DEMODULATORS` under ``cls.name``."""
    if not cls.name:
        raise ValueError(f"{cls.__name__} must define a 'name'")
    DEMODULATORS[cls.name] = cls
    return cls


def make_demodulator(mode: str, input_rate: float, **kwargs: Any) -> Demodulator:
    """Instantiate a demodulator by name (``wbfm``, ``nbfm``, ``am``, ``usb``, ``lsb``).

    ``None``-valued keyword arguments are ignored (so the mode's defaults apply).
    """
    try:
        cls = DEMODULATORS[mode]
    except KeyError:
        raise ValueError(
            f"unknown demodulator {mode!r}; available: {sorted(DEMODULATORS)}"
        ) from None
    return cls(input_rate, **{k: v for k, v in kwargs.items() if v is not None})
