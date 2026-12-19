"""Pydantic configuration models.

Frequencies and rates accept human-friendly strings (``"100.1M"``, ``"2.4MS/s"``) anywhere
a number is expected, both in Python and in TOML preset files.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

from radiokit.units import parse_freq, parse_rate

__all__ = ["DemodSettings", "Freq", "Preset", "RadioSettings", "Rate"]

log = logging.getLogger(__name__)


def _freq(v: Any) -> Any:
    return parse_freq(v) if isinstance(v, str) else v


def _rate(v: Any) -> Any:
    return parse_rate(v) if isinstance(v, str) else v


Freq = Annotated[float, BeforeValidator(_freq)]
Rate = Annotated[float, BeforeValidator(_rate)]

DemodMode = Literal["wbfm", "nbfm", "am", "usb", "lsb"]


class RadioSettings(BaseModel):
    """Receiver (tuner) settings for an RTL-SDR.

    Attributes:
        center_freq: Frequency to receive (Hz). With ``lo_offset_hz`` the hardware is tuned
            elsewhere but the *stream* stays centered here.
        sample_rate: 225-300 kS/s or 900 kS/s - 3.2 MS/s; 2.4 MS/s is the max reliable rate.
        gain: Tuner gain in dB (snapped to the nearest valid step) or ``"auto"`` (tuner AGC).
        ppm: Frequency correction. The V3 has a 1 PPM TCXO, so 0 is usually fine.
        bias_tee: Enable the 4.5 V bias tee on the antenna port. **Off by default**: only
            enable when an LNA/active antenna needs power and nothing DC-shorts the input.
        direct_sampling: 0 = off, 1 = I-branch, 2 = Q-branch (the V3's HF input, 0.5-28.8 MHz).
        lo_offset_hz: Tune the hardware this far from ``center_freq`` and shift back digitally,
            moving the DC spike away from the signal of interest.
        dc_block: Apply a software DC blocker to the stream.
        device_index: Which dongle (see ``radio devices``).
        serial: Select the dongle by serial number instead of index.
    """

    model_config = ConfigDict(extra="forbid")

    center_freq: Freq
    sample_rate: Rate = 2.4e6
    gain: float | Literal["auto"] = "auto"
    ppm: int = 0
    bias_tee: bool = False
    direct_sampling: Literal[0, 1, 2] = 0
    lo_offset_hz: Freq = 0.0
    dc_block: bool = False
    device_index: int = 0
    serial: str | None = None

    @field_validator("sample_rate")
    @classmethod
    def _check_rate(cls, v: float) -> float:
        from radiokit.device import check_sample_rate

        check_sample_rate(v)
        return v

    @field_validator("gain", mode="before")
    @classmethod
    def _parse_gain(cls, v: Any) -> Any:
        if isinstance(v, str) and v.strip().lower() in ("auto", "agc"):
            return "auto"
        if isinstance(v, str):
            return float(v.lower().removesuffix("db"))
        return v


class DemodSettings(BaseModel):
    """Demodulator settings.

    Attributes:
        mode: ``wbfm``, ``nbfm``, ``am``, ``usb`` or ``lsb``.
        audio_rate: Output audio sample rate.
        offset_hz: Signal offset from the stream center (tune inside a wider capture).
        deemphasis_us: FM de-emphasis time constant: 50 µs (Europe/most of the world) or
            75 µs (Americas, South Korea). ``0`` disables it.
        bandwidth_hz: Channel bandwidth override (mode-specific default when omitted).
        squelch_db: Mute audio when channel power is below this (dBFS); NBFM/AM only.
    """

    model_config = ConfigDict(extra="forbid")

    mode: DemodMode = "wbfm"
    audio_rate: int = 48_000
    offset_hz: Freq = 0.0
    deemphasis_us: float | None = None
    bandwidth_hz: Freq | None = None
    squelch_db: float | None = None


class Preset(BaseModel):
    """A named bundle of radio + demod (+ decoder) settings, loaded from TOML."""

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    radio: RadioSettings
    demod: DemodSettings | None = None
    decoder: str | None = None
    decoder_options: dict[str, Any] = Field(default_factory=dict)
    notes: str = ""
