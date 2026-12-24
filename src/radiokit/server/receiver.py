"""The listening receiver: IQ blocks in, continuous 48 kHz audio out."""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, replace
from typing import Any, Literal, Self, get_args

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from radiokit.config.models import DemodMode
from radiokit.demod import DEMODULATORS, Demodulator, make_demodulator
from radiokit.demod.ssb import SSB_LOW_CUT_HZ, ssb_high_cut
from radiokit.device import TUNER_FREQ_RANGE
from radiokit.dsp.power import clip_fraction
from radiokit.dsp.types import FloatArray
from radiokit.server.workers import IqBlock

__all__ = [
    "AUDIO_RATE",
    "MODES",
    "AudioChunk",
    "ModeLimits",
    "Receiver",
    "ReceiverSettings",
    "channel_fits",
    "mode_options",
    "place_center",
]

AUDIO_RATE = 48_000
#: Longest gap filled with silence. After more than this, listeners simply hear a pause.
_MAX_FILL_S = 0.5
#: Signal fed to a new demodulator before it is heard, so its filters have settled.
_PRIME_S = 0.04
#: Distance kept from the DC spike when choosing where to tune the hardware.
_DC_CLEARANCE_HZ = 250e3


@dataclass(frozen=True)
class ModeLimits:
    """Allowed (two-sided) channel bandwidth for a mode, Hz."""

    min_bandwidth: float
    max_bandwidth: float
    #: Tuning step offered first.
    step: float


MODES: dict[str, ModeLimits] = {
    "wbfm": ModeLimits(50e3, 225e3, 100e3),
    "nbfm": ModeLimits(3e3, 50e3, 12.5e3),
    "am": ModeLimits(2e3, 30e3, 5e3),
    "usb": ModeLimits(1e3, 12e3, 100.0),
    "lsb": ModeLimits(1e3, 12e3, 100.0),
}
assert set(MODES) == set(get_args(DemodMode))


def mode_options() -> list[dict[str, Any]]:
    """What the browser needs to know about each mode, including how to draw its channel."""
    out = []
    for name, limits in MODES.items():
        ssb = name in ("usb", "lsb")
        out.append(
            {
                "name": name,
                "default_bandwidth": DEMODULATORS[name].default_bandwidth,
                "min_bandwidth": limits.min_bandwidth,
                "max_bandwidth": limits.max_bandwidth,
                "step": limits.step,
                # Passband edges: far = far_ratio * bandwidth. SSB has one side, from `near`.
                "side": {"usb": 1, "lsb": -1}.get(name, 0),
                "near": SSB_LOW_CUT_HZ if ssb else 0.0,
                "far_ratio": ssb_high_cut(1.0) if ssb else 0.5,
            }
        )
    return out


class ReceiverSettings(BaseModel):
    """What to listen to. ``freq`` is absolute, so it doesn't change with the hardware tuning."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    freq: float = Field(ge=0, le=TUNER_FREQ_RANGE[1])
    mode: DemodMode = "wbfm"
    #: ``None`` means the mode's default.
    bandwidth_hz: float | None = None
    squelch_db: float | None = Field(default=None, ge=-120, le=0)
    deemphasis_us: Literal[0, 50, 75] = 50

    @model_validator(mode="after")
    def _check_bandwidth(self) -> Self:
        limits = MODES[self.mode]
        if not limits.min_bandwidth <= self.bandwidth <= limits.max_bandwidth:
            raise ValueError(
                f"{self.mode} bandwidth must be {limits.min_bandwidth / 1e3:g}-"
                f"{limits.max_bandwidth / 1e3:g} kHz"
            )
        return self

    @property
    def bandwidth(self) -> float:
        """Channel bandwidth in force, Hz."""
        return self.bandwidth_hz or DEMODULATORS[self.mode].default_bandwidth

    def make_demodulator(self, sample_rate: float, offset_hz: float) -> Demodulator:
        """Build the matching radiokit demodulator."""
        options: dict[str, Any] = {}
        if self.mode in ("wbfm", "nbfm"):
            # De-emphasis is a broadcast convention; it only applies to WBFM.
            options["deemphasis_us"] = self.deemphasis_us if self.mode == "wbfm" else 0
        elif self.mode == "am":
            # Widening the channel should also let the wider audio through.
            options["audio_cutoff_hz"] = max(5e3, self.bandwidth / 2)
        return make_demodulator(
            self.mode,
            sample_rate,
            audio_rate=AUDIO_RATE,
            offset_hz=offset_hz,
            bandwidth_hz=self.bandwidth,
            squelch_db=self.squelch_db,
            **options,
        )


def channel_fits(freq: float, bandwidth: float, center: float, sample_rate: float) -> bool:
    """Whether a channel lies entirely inside the captured band."""
    return abs(freq - center) + bandwidth / 2 <= sample_rate / 2


def place_center(freq: float, bandwidth: float, sample_rate: float) -> float:
    """Hardware frequency at which to receive ``freq``, clear of the DC spike if possible."""
    room = sample_rate / 2 - bandwidth / 2
    wanted = max(bandwidth, min(_DC_CLEARANCE_HZ, sample_rate / 4))
    distance = max(0.0, min(wanted, room))
    above = freq + distance
    return above if above <= TUNER_FREQ_RANGE[1] else freq - distance


@dataclass(frozen=True)
class AudioChunk:
    """Audio for one IQ block plus what the meters show."""

    samples: FloatArray
    #: Mean channel power (dBFS), ``None`` if the channel is outside this block's band.
    level_db: float | None
    squelched: bool
    #: Fraction of raw IQ samples at full scale.
    clipped: float


class Receiver:
    """Stateful block → audio converter whose settings can change at any time.

    * **Tuning** moves the oscillator of the running demodulator: no click, nothing rebuilt.
    * **Squelch level** changes in place.
    * **Mode, bandwidth and de-emphasis** need new filters. The new demodulator is warmed up on
      the signal just heard and cross-faded in over one block.
    * **Time never slips:** lost samples, and blocks received while the hardware was tuned
      elsewhere, become silence of the same length.
    """

    def __init__(self, settings: ReceiverSettings) -> None:
        self._lock = threading.Lock()
        self._settings = settings
        self._active = settings
        self._demod: Demodulator | None = None
        self._recent: deque[IqBlock] = deque()
        self._last: IqBlock | None = None
        self._owed = 0.0  # fraction of an audio sample of silence still due

    @property
    def settings(self) -> ReceiverSettings:
        """Settings in force for the next block."""
        with self._lock:
            return self._settings

    @settings.setter
    def settings(self, value: ReceiverSettings) -> None:
        with self._lock:
            self._settings = value

    def process(self, block: IqBlock) -> AudioChunk:
        """Demodulate one block."""
        settings = self.settings
        last = self._last
        if last is not None and (last.epoch, last.sample_rate) != (block.epoch, block.sample_rate):
            last = self._demod = None
            self._recent.clear()
        parts: list[FloatArray] = []
        if last is not None and block.sample_index > last.end_index:
            parts.append(self._silence(block.sample_index - last.end_index, block.sample_rate))
            self._recent.clear()

        offset = settings.freq - block.center_freq
        fits = channel_fits(settings.freq, settings.bandwidth, block.center_freq, block.sample_rate)
        demod = self._demod
        if not fits:
            parts.append(self._silence(block.samples.size, block.sample_rate))
            self._demod = demod = None
            self._recent.clear()
        elif demod is None:
            demod = self._demod = settings.make_demodulator(block.sample_rate, offset)
            parts.append(demod.process(block.samples))
        elif self._needs_rebuild(settings):
            parts.append(self._crossfade(demod, settings, block, offset))
            demod = self._demod
        else:
            if demod.channel.offset_hz != offset:
                demod.retune(offset)
            demod.squelch.threshold_db = settings.squelch_db
            parts.append(demod.process(block.samples))

        self._active = settings
        self._last = replace(block, samples=block.samples[:0], sample_index=block.end_index)
        self._remember(block)
        return AudioChunk(
            samples=np.concatenate(parts) if len(parts) > 1 else parts[0],
            level_db=demod.channel_power_db if demod is not None else None,
            squelched=demod is not None and demod.squelched,
            clipped=clip_fraction(block.samples),
        )

    def silence(self, block: IqBlock) -> AudioChunk:
        """Silence as long as ``block``, for one that isn't meant for listening."""
        self._demod = None
        self._recent.clear()
        self._last = replace(block, samples=block.samples[:0], sample_index=block.end_index)
        return AudioChunk(
            samples=self._silence(block.samples.size, block.sample_rate),
            level_db=None,
            squelched=False,
            clipped=clip_fraction(block.samples),
        )

    def _needs_rebuild(self, new: ReceiverSettings) -> bool:
        old = self._active
        return (new.mode, new.bandwidth, new.deemphasis_us) != (
            old.mode,
            old.bandwidth,
            old.deemphasis_us,
        )

    def _crossfade(
        self, old: Demodulator, settings: ReceiverSettings, block: IqBlock, offset: float
    ) -> FloatArray:
        new = settings.make_demodulator(block.sample_rate, offset)
        for b in self._recent:
            there = settings.freq - b.center_freq
            if channel_fits(settings.freq, settings.bandwidth, b.center_freq, b.sample_rate):
                new.channel.retune(there)
                new.process(b.samples)
        new.channel.retune(offset)
        a, b_ = old.process(block.samples), new.process(block.samples)
        n = min(a.size, b_.size)  # the two may differ by a sample
        fade = np.linspace(0.0, 1.0, n, dtype=np.float32)
        self._demod = new
        out: FloatArray = np.concatenate([a[:n] * (1 - fade) + b_[:n] * fade, b_[n:]])
        return out

    def _remember(self, block: IqBlock) -> None:
        """Keep the latest blocks for warming up a new demodulator."""
        self._recent.append(block)
        while (len(self._recent) - 1) * block.samples.size >= _PRIME_S * block.sample_rate:
            self._recent.popleft()

    def _silence(self, samples: int, sample_rate: float) -> FloatArray:
        self._owed += min(samples / sample_rate, _MAX_FILL_S) * AUDIO_RATE
        n = int(self._owed)
        self._owed -= n
        return np.zeros(n, dtype=np.float32)
