"""What the browser may ask the engine to do with a source, and how presets map onto it.

**No digital offset tuning here.** ``RadioSettings.lo_offset_hz`` makes a source tune the
hardware off to one side and shift the *whole stream* back digitally. That is fine for one
channel, but the shift is circular: the strip that leaves one band edge re-enters at the other,
so a full-bandwidth waterfall would show it at the wrong frequency (and an 8-bit recording of
the shifted stream is no longer lossless). The engine therefore always streams what the
hardware captured. A preset's offset only decides where the *hardware* is tuned; the wanted
signal is then found off-center, away from the DC spike.
"""

from __future__ import annotations

from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from radiokit.config.models import Preset, RadioSettings
from radiokit.device import (
    DIRECT_SAMPLING_RANGE,
    MAX_RELIABLE_RATE,
    TUNER_FREQ_RANGE,
    VALID_RATE_RANGES,
)
from radiokit.sources.base import SampleSource

__all__ = [
    "FFT_SIZES",
    "MAX_ROWS_PER_S",
    "MIN_ROWS_PER_S",
    "SAMPLE_RATES",
    "SourceConfig",
    "SourceKind",
    "SpectrumSettings",
    "block_size_for",
    "build_source",
    "check_center_freq",
    "preset_summary",
]

SourceKind = Literal["simulated", "rtlsdr"]

#: Sample rates offered in the UI (Hz). Rates above ``MAX_RELIABLE_RATE`` may drop samples.
SAMPLE_RATES = (250e3, 1.024e6, 1.4e6, 1.8e6, 2.048e6, 2.4e6, 2.8e6, 3.2e6)
FFT_SIZES = (512, 1024, 2048, 4096, 8192, 16384)
MIN_ROWS_PER_S = 5.0
MAX_ROWS_PER_S = 100.0

#: Seconds of signal the USB queue holds while the engine is busy.
USB_QUEUE_SECONDS = 3.0
#: Give up on a silent dongle after this long.
READ_TIMEOUT_S = 3.0
#: Blocks are a multiple of this (librtlsdr transfers are multiples of 16 KiB = 8192 samples).
_BLOCK_QUANTUM = 8192
_TARGET_BLOCK_S = 0.0137


def block_size_for(sample_rate: float) -> int:
    """Samples per block: about 14 ms, where the 8192-sample granularity allows it."""
    return _BLOCK_QUANTUM * max(1, round(sample_rate * _TARGET_BLOCK_S / _BLOCK_QUANTUM))


def check_center_freq(kind: SourceKind, freq: float, direct_sampling: int) -> None:
    """Reject frequencies the dongle cannot tune (pyrtlsdr closes the device if one fails)."""
    if kind != "rtlsdr":
        return
    lo, hi = DIRECT_SAMPLING_RANGE if direct_sampling else TUNER_FREQ_RANGE
    if not lo <= freq <= hi:
        raise ValueError(
            f"{freq / 1e6:.4f} MHz is outside the dongle's {lo / 1e6:g}-{hi / 1e6:g} MHz range"
            + ("" if direct_sampling else " (use direct sampling below 24 MHz)")
        )


class SourceConfig(BaseModel):
    """A source to open. ``center_freq`` is where the hardware is tuned."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    kind: SourceKind
    center_freq: float = Field(default=100e6, ge=0, le=TUNER_FREQ_RANGE[1])
    sample_rate: float = 2.4e6
    gain: float | Literal["auto"] = "auto"
    ppm: int = Field(default=0, ge=-200, le=200)
    direct_sampling: Literal[0, 1, 2] = 0
    device_index: int = Field(default=0, ge=0, le=15)

    @field_validator("sample_rate")
    @classmethod
    def _check_rate(cls, v: float) -> float:
        if not any(lo <= v <= hi for lo, hi in VALID_RATE_RANGES):
            raise ValueError("sample rate must be 225-300 kS/s or 0.9-3.2 MS/s")
        return v

    @model_validator(mode="after")
    def _check_freq(self) -> Self:
        check_center_freq(self.kind, self.center_freq, self.direct_sampling)
        return self

    @classmethod
    def from_radio(cls, kind: SourceKind, radio: RadioSettings) -> SourceConfig:
        """Convert radio settings, turning a digital offset into a hardware one.

        The bias tee is deliberately not carried over: it must be switched on explicitly.
        """
        return cls(
            kind=kind,
            center_freq=radio.center_freq + radio.lo_offset_hz,
            sample_rate=radio.sample_rate,
            gain=radio.gain,
            ppm=radio.ppm,
            direct_sampling=radio.direct_sampling,
            device_index=radio.device_index,
        )

    def to_radio(self) -> RadioSettings:
        """Settings for the source constructors (never with a digital offset)."""
        return RadioSettings(**self.model_dump(exclude={"kind"}))


class SpectrumSettings(BaseModel):
    """FFT size and speed of the waterfall (shared by all connected browsers)."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    nfft: int = 4096
    rows_per_s: float = Field(default=30.0, ge=MIN_ROWS_PER_S, le=MAX_ROWS_PER_S)

    @field_validator("nfft")
    @classmethod
    def _check_nfft(cls, v: int) -> int:
        if v not in FFT_SIZES:
            raise ValueError(f"FFT size must be one of {', '.join(map(str, FFT_SIZES))}")
        return v


def build_source(config: SourceConfig) -> SampleSource:
    """Create the (unopened) source for ``config``."""
    radio = config.to_radio()
    if config.kind == "simulated":
        from radiokit.sources.synthetic import simulated_radio

        return simulated_radio(radio)
    from radiokit.sources.rtlsdr import RtlSdrSource

    return RtlSdrSource.from_settings(
        radio, queue_seconds=USB_QUEUE_SECONDS, read_timeout_s=READ_TIMEOUT_S
    )


def preset_summary(preset: Preset) -> dict[str, Any]:
    """What the browser needs to offer and apply a preset."""
    source = SourceConfig.from_radio("simulated", preset.radio)
    return {
        "name": preset.name,
        "description": preset.description,
        "freq": preset.radio.center_freq,
        "source": source.model_dump(exclude={"kind"}),
    }


def rate_options() -> list[dict[str, Any]]:
    """Sample rates to offer, flagging those that may drop samples."""
    return [{"rate": r, "reliable": r <= MAX_RELIABLE_RATE} for r in SAMPLE_RATES]
