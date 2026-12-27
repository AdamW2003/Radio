"""What the browser may ask the engine to do with a source, and how presets map onto it.

**No digital offset tuning here.** ``RadioSettings.lo_offset_hz`` makes a source tune the
hardware off to one side and shift the *whole stream* back digitally. That is fine for one
channel, but the shift is circular: the strip that leaves one band edge re-enters at the other,
so a full-bandwidth waterfall would show it at the wrong frequency (and an 8-bit recording of
the shifted stream is no longer lossless). The engine therefore always streams what the
hardware captured. A preset's offset only decides where the *hardware* is tuned, and the
receiver picks the wanted signal out of the band. Presets without an offset get one here too, so
the DC spike never lands on what you are listening to.
"""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from radiokit.config.models import Preset, RadioSettings
from radiokit.config.satellites import ISS
from radiokit.device import (
    DIRECT_SAMPLING_RANGE,
    MAX_RELIABLE_RATE,
    TUNER_FREQ_RANGE,
    VALID_RATE_RANGES,
)
from radiokit.server.receiver import ReceiverSettings, place_center
from radiokit.sources.base import SampleSource

__all__ = [
    "ADSB_GAIN_DB",
    "AIS_GAIN_DB",
    "BALLOON_GAIN_DB",
    "BLOCK_S",
    "FFT_SIZES",
    "ISS_SSTV_HZ",
    "MAX_ROWS_PER_S",
    "MIN_ROWS_PER_S",
    "SAMPLE_RATES",
    "Location",
    "PassSettings",
    "SatelliteSettings",
    "SourceConfig",
    "SourceKind",
    "SpectrumSettings",
    "SstvSettings",
    "block_size_for",
    "build_source",
    "check_center_freq",
    "preset_summary",
    "rate_options",
    "read_settings",
    "receiver_for",
]

SourceKind = Literal["simulated", "rtlsdr", "recording"]

#: Sample rates offered in the UI (Hz). Rates above ``MAX_RELIABLE_RATE`` may drop samples.
SAMPLE_RATES = (250e3, 1.024e6, 1.4e6, 1.8e6, 2.048e6, 2.4e6, 2.8e6, 3.2e6)
FFT_SIZES = (512, 1024, 2048, 4096, 8192, 16384)
MIN_ROWS_PER_S = 5.0
MAX_ROWS_PER_S = 100.0

#: Gain for tracking aircraft: all the tuner has, as in the ``adsb_1090`` preset.
ADSB_GAIN_DB = 49.6
#: Gain for tracking weather balloons, as in the ``rs41`` preset.
BALLOON_GAIN_DB = 40.0
#: Gain for tracking ships, as in the ``ais`` preset. Less, because VHF has strong neighbors.
AIS_GAIN_DB = 40.0

#: Downlink used by the ISS for SSTV.
ISS_SSTV_HZ = 145.8e6

#: Seconds of signal the USB queue holds while the engine is busy.
USB_QUEUE_SECONDS = 3.0
#: Give up on a silent dongle after this long.
READ_TIMEOUT_S = 3.0
#: Blocks are a multiple of this (librtlsdr transfers are multiples of 16 KiB = 8192 samples).
_BLOCK_QUANTUM = 8192
#: Length aimed for, short enough to respond at once to tuning.
BLOCK_S = 0.0137


def block_size_for(sample_rate: float) -> int:
    """Samples per block from a dongle: about 14 ms, where the 8192-sample steps allow it."""
    return _BLOCK_QUANTUM * max(1, round(sample_rate * BLOCK_S / _BLOCK_QUANTUM))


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
    """A source to open. ``center_freq`` is where the hardware is tuned.

    For a recording, frequency and sample rate come from the file; the engine fills them in.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    kind: SourceKind
    center_freq: float = Field(default=100e6, ge=0, le=TUNER_FREQ_RANGE[1])
    sample_rate: float = 2.4e6
    gain: Annotated[float, Field(ge=-10, le=100)] | Literal["auto"] = "auto"
    ppm: int = Field(default=0, ge=-200, le=200)
    direct_sampling: Literal[0, 1, 2] = 0
    device_index: int = Field(default=0, ge=0, le=15)
    #: Which recording to play: an id from the recordings folder.
    recording: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.kind == "recording") != (self.recording is not None):
            raise ValueError("'recording' goes with a source of kind 'recording'")
        if self.kind != "recording" and not any(
            lo <= self.sample_rate <= hi for lo, hi in VALID_RATE_RANGES
        ):
            raise ValueError("sample rate must be 225-300 kS/s or 0.9-3.2 MS/s")
        check_center_freq(self.kind, self.center_freq, self.direct_sampling)
        return self

    @classmethod
    def from_radio(
        cls, kind: SourceKind, radio: RadioSettings, receiver: ReceiverSettings | None = None
    ) -> SourceConfig:
        """Convert radio settings, turning a digital offset into a hardware one.

        With a ``receiver`` and no offset, the hardware is placed clear of the channel. The
        bias tee is deliberately not carried over: it must be switched on explicitly.
        """
        center = radio.center_freq + radio.lo_offset_hz
        if receiver is not None and not radio.lo_offset_hz:
            center = place_center(receiver.freq, receiver.bandwidth, radio.sample_rate)
        return cls(
            kind=kind,
            center_freq=center,
            sample_rate=radio.sample_rate,
            gain=radio.gain,
            ppm=radio.ppm,
            direct_sampling=radio.direct_sampling,
            device_index=radio.device_index,
        )

    def to_radio(self) -> RadioSettings:
        """Settings for the source constructors (never with a digital offset)."""
        return RadioSettings(**self.model_dump(exclude={"kind", "recording"}))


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


class SstvSettings(BaseModel):
    """SSTV decoding. ``freq`` is absolute and independent of what is being listened to."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    on: bool = False
    freq: float = Field(default=ISS_SSTV_HZ, ge=0, le=TUNER_FREQ_RANGE[1])
    mode: Literal["auto", "pd120", "pd180", "robot36"] = "auto"


class Location(BaseModel):
    """Where the antenna is: degrees north and east, and meters above sea level."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    altitude_m: float = Field(default=0, ge=-500, le=9000)


class SatelliteSettings(BaseModel):
    """What the user has set for one satellite."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    #: In the Satellites tab.
    shown: bool = True
    #: Id of the downlink to use, or ``None`` for the first one.
    downlink: str | None = None
    #: Record passes by themselves.
    auto_record: bool = False
    #: Passes that stay lower than this (degrees) are not recorded by themselves.
    min_elevation: float = Field(default=20, ge=0, le=90)


class PassSettings(BaseModel):
    """What the user has set, as stored on disk.

    Everything has a default, so files of older versions stay valid. See ``read_settings``.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    location: Location | None = None
    #: By id. Satellites that aren't mentioned have the defaults.
    satellites: dict[str, SatelliteSettings] = Field(default_factory=dict)
    #: Ids, the most important first: which one is received if two pass at the same time. Those that
    #: aren't mentioned follow in their usual order.
    order: tuple[str, ...] = ()

    def of(self, satellite: str) -> SatelliteSettings:
        """The settings of one satellite."""
        return self.satellites.get(satellite) or SatelliteSettings()


#: Settings that were about the space station when it was the only satellite.
_OF_THE_STATION = ("auto_record", "min_elevation")


def read_settings(text: str) -> tuple[PassSettings, list[str]]:
    """Read stored settings, and say which of them had to be left out.

    What isn't understood, because it is damaged or from another version, must not cost the user the
    location that was typed in.

    Raises:
        ValueError: There is nothing to be read.
    """
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("not a table of settings")
    good: dict[str, Any] = {}
    station: dict[str, Any] = {}
    ignored: list[str] = []
    for name, value in data.items():
        old = name in _OF_THE_STATION
        try:
            (SatelliteSettings if old else PassSettings).model_validate({name: value})
        except ValidationError:
            ignored.append(name)
            continue
        (station if old else good)[name] = value
    if station:
        others = good.get("satellites", {})
        good["satellites"] = {**others, ISS: {**station, **others.get(ISS, {})}}
    return PassSettings.model_validate(good), ignored


def build_source(config: SourceConfig) -> SampleSource:
    """Create the (unopened) live source for ``config``."""
    radio = config.to_radio()
    if config.kind == "simulated":
        from radiokit.sources.synthetic import simulated_radio

        return simulated_radio(radio)
    from radiokit.sources.rtlsdr import RtlSdrSource

    return RtlSdrSource.from_settings(
        radio, queue_seconds=USB_QUEUE_SECONDS, read_timeout_s=READ_TIMEOUT_S
    )


def receiver_for(preset: Preset | None, freq: float) -> ReceiverSettings | None:
    """How to listen to ``freq``.

    Without a preset: broadcast FM in the broadcast band, else narrow FM. ``None`` for a preset
    that has no demodulator; its signal is not meant for listening and stays centered.
    """
    if preset is None:
        return ReceiverSettings(freq=freq, mode="wbfm" if 87.5e6 <= freq <= 108e6 else "nbfm")
    if preset.demod is None:
        return None
    d = preset.demod
    deemphasis = 50 if d.deemphasis_us is None else round(d.deemphasis_us)
    return ReceiverSettings(
        freq=freq + d.offset_hz,
        mode=d.mode,
        bandwidth_hz=d.bandwidth_hz,
        squelch_db=d.squelch_db,
        deemphasis_us=deemphasis if deemphasis in (0, 75) else 50,
    )


def preset_summary(preset: Preset) -> dict[str, Any]:
    """What the browser needs to offer and apply a preset."""
    receiver = receiver_for(preset, preset.radio.center_freq)
    source = SourceConfig.from_radio("simulated", preset.radio, receiver)
    return {
        "name": preset.name,
        "description": preset.description,
        "freq": preset.radio.center_freq,
        "source": source.model_dump(exclude={"kind", "recording"}),
        "receiver": receiver.model_dump() if receiver else None,
        "decoder": preset.decoder,
    }


def rate_options() -> list[dict[str, Any]]:
    """Sample rates to offer, flagging those that may drop samples."""
    return [{"rate": r, "reliable": r <= MAX_RELIABLE_RATE} for r in SAMPLE_RATES]
