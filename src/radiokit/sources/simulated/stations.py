"""Simulated stations with sound or pictures: FM broadcast with RDS, airband and SSTV."""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from radiokit.dsp.types import Float64Array
from radiokit.sources.simulated.emitters import (
    TWO_PI,
    AmTone,
    Emitter,
    FmTone,
    Intermittent,
    amplitude,
)

if TYPE_CHECKING:
    from radiokit.rds.encoder import Data

__all__ = ["FmStation", "SstvStation", "airband_stations", "fm_stations"]


@dataclass
class FmStation(Emitter):
    """An FM broadcast station with everything it sends: sound, pilot tone, stereo and RDS.

    Attributes:
        freq: Carrier frequency (Hz).
        audio_hz: Tones that are the same left and right.
        side_hz: Tones that are opposite left and right, so they are only heard in stereo.
        rds: Gives the RDS group with number 0, 1, 2 and so on (see :mod:`radiokit.rds.encoder`).
        pilot: Send the pilot tone, by which receivers know that there is stereo.
        audio_deviation_hz, side_deviation_hz, pilot_deviation_hz, rds_deviation_hz: Peak deviation
            by each part. Together they may be 75 kHz. The usual one for RDS is 2 kHz.
        rds_error_hz: Error of the RDS subcarrier. Up to 6 Hz are allowed.
        rds_phase: Of the subcarrier, in radians.
    """

    freq: float
    audio_hz: Sequence[float] = (440.0, 550.0, 660.0)
    side_hz: Sequence[float] = ()
    rds: Callable[[int], Data] | None = None
    pilot: bool = True
    power_dbfs: float = -20.0
    audio_deviation_hz: float = 55e3
    side_deviation_hz: float = 8e3
    pilot_deviation_hz: float = 6.75e3
    rds_deviation_hz: float = 2e3
    rds_error_hz: float = 0.0
    rds_phase: float = 0.0

    #: The phase is worked out at this rate, which is enough for its 60 kHz, and between these times
    #: it is a straight line. That takes less time than working it out for each sample.
    _RATE = 480e3
    _PILOT_HZ = 19e3

    def __post_init__(self) -> None:
        from radiokit.rds.encoder import Waveform

        self.bandwidth = 2 * (75e3 + 60e3)
        self._waveform = Waveform(self.rds) if self.rds is not None else None

    def _phase(self, first: int, last: int) -> Float64Array:
        """Phase of the carrier in radians at these multiples of 1/_RATE s.

        The deviation, integrated: ``cos(2π f t)`` becomes ``sin(2π f t) / f``.
        """
        t = np.arange(first, last) / self._RATE
        phase = np.zeros(t.size)
        for f in self.audio_hz:
            phase += self.audio_deviation_hz / len(self.audio_hz) / f * np.sin(TWO_PI * f * t)
        if self.pilot:
            phase += self.pilot_deviation_hz / self._PILOT_HZ * np.sin(TWO_PI * self._PILOT_HZ * t)
            for f in self.side_hz:  # times cos(2π 38 kHz t), without a carrier
                for sideband in (2 * self._PILOT_HZ - f, 2 * self._PILOT_HZ + f):
                    part = self.side_deviation_hz / len(self.side_hz) / 2 / sideband
                    phase += part * np.sin(TWO_PI * sideband * t)
        if self._waveform is not None:
            subcarrier = 3 * self._PILOT_HZ + self.rds_error_hz
            around = np.arange(first - 1, last + 1) / self._RATE
            level = self._waveform(around * subcarrier / 48)
            slope = (level[2:] - level[:-2]) * self._RATE / 2
            turn = TWO_PI * subcarrier * t + self.rds_phase
            # Integrated by parts. What is left out is 0.2% of it.
            phase += (self.rds_deviation_hz / subcarrier) * (
                level[1:-1] * np.sin(turn) + slope / (TWO_PI * subcarrier) * np.cos(turn)
            )
        return phase

    def _signal(self, t: Float64Array, offset: float) -> np.ndarray:
        if t.size == 0:
            return np.zeros(0, dtype=np.complex128)
        first, last = math.floor(t[0] * self._RATE), math.floor(t[-1] * self._RATE) + 2
        phase = np.interp(t * self._RATE, np.arange(first, last), self._phase(first, last))
        return np.asarray(np.exp(1j * (phase + TWO_PI * offset * t)))

    def baseband(self, t: Float64Array) -> np.ndarray:
        return self._signal(t, 0.0)

    def render(self, t: Float64Array, center_freq: float, sample_rate: float) -> np.ndarray:
        offset = self.freq - center_freq
        if abs(offset) - self.bandwidth / 2 > sample_rate / 2:
            return np.zeros(t.size, dtype=np.complex128)
        return np.asarray(amplitude(self.power_dbfs) * self._signal(t, offset))


@dataclass
class SstvStation(Emitter):
    """An FM station that sends a picture by SSTV over and over, with a pause in between.

    Attributes:
        freq: Carrier frequency (Hz).
        mode: SSTV mode (see :data:`radiokit.sstv.MODES`).
        image: RGB picture; a test card by default.
        deviation_hz: Peak deviation.
        pause_s: Unmodulated carrier between pictures.
        doppler_cycles: Doppler shift, accumulated: carrier cycles gained up to time ``t``.
    """

    freq: float
    mode: str = "pd120"
    image: np.ndarray | None = None
    deviation_hz: float = 3.5e3
    power_dbfs: float = -30.0
    pause_s: float = 5.0
    doppler_cycles: Callable[[Float64Array], Float64Array] | None = None

    _RATE = 48_000.0

    def __post_init__(self) -> None:
        from radiokit.sstv import color_card, find_mode

        self.bandwidth = 2 * (self.deviation_hz + 2.3e3)
        self._mode = find_mode(self.mode)
        if self.image is None:
            self.image = color_card(self._mode)
        self._pieces = self._make_pieces()
        # Phase of the carrier (cycles) at every 1/_RATE s of one repetition. It is worked out
        # a line at a time when first needed, so that starting the source takes no time.
        self._phase: Float64Array = np.zeros(1)
        self._known = 1
        self._tone_cycles = 0.0
        self._ends_at = 0.0  # end of the pieces taken so far, seconds
        self.repeat_s = 0.910 + self._mode.duration_s + self.pause_s

    def _make_pieces(self) -> Iterator[tuple[Float64Array, Float64Array]]:
        from radiokit.sstv.encoder import tones

        assert self.image is not None
        yield from tones(self.image, self._mode)
        yield np.array([self.pause_s + 0.1]), np.array([0.0])

    def _extend(self, samples: int) -> None:
        """Compute the phase table up to ``samples`` entries."""
        if self._phase.size == 1:
            self._phase = np.zeros(math.ceil((self.repeat_s + 0.05) * self._RATE) + 2)
        while self._known < samples:
            durations, freqs = next(self._pieces)
            ends = self._ends_at + np.cumsum(durations)
            self._ends_at = float(ends[-1])
            stop = min(math.floor(self._ends_at * self._RATE) + 1, self._phase.size)
            t = (np.arange(self._known, stop) - 0.5) / self._RATE
            f = freqs[np.minimum(np.searchsorted(ends, t, side="right"), freqs.size - 1)]
            cycles = self._tone_cycles + np.cumsum(f) / self._RATE
            audio = np.where(f > 0, np.sin(TWO_PI * cycles), 0.0)
            if cycles.size:
                self._tone_cycles = float(cycles[-1])
                last = self._phase[self._known - 1]
                self._phase[self._known : stop] = last + self.deviation_hz / self._RATE * np.cumsum(
                    audio
                )
            self._known = stop

    def baseband(self, t: Float64Array) -> np.ndarray:
        at = np.mod(t, self.repeat_s) * self._RATE
        self._extend(int(np.max(at)) + 2)
        i = at.astype(np.int64)
        phase = self._phase[i] + (self._phase[i + 1] - self._phase[i]) * (at - i)
        if self.doppler_cycles is not None:
            phase = phase + self.doppler_cycles(t)
        return np.asarray(np.exp(1j * TWO_PI * phase))


def fm_stations() -> list[Emitter]:
    """Invented stations. No country has PI codes that begin with 0.

    One sends nothing but sound, one is mono without a pilot tone, and one uses its name for texts.
    """
    from radiokit.rds import encoder as enc

    #: It is always New Year in the simulation.
    midnight = dt.datetime(2026, 1, 1, tzinfo=dt.timezone(dt.timedelta(hours=1)))

    def on_air(pi: int, kind: int, *programmes: list[Data]) -> Callable[[int], Data]:
        """The programmes one after the other, half a minute each, and the time once a minute."""

        def group(number: int) -> Data:
            seconds = number / enc.GROUPS_PER_S
            before = (number - 1) / enc.GROUPS_PER_S
            if seconds // 60 != before // 60:
                when = midnight + dt.timedelta(minutes=seconds // 60)
                return enc.clock_group(pi, when, programme_type=kind)
            now = programmes[int(seconds // 30) % len(programmes)]
            return now[number % len(now)]

        return group

    def changing(number: int) -> Data:
        """A new piece every four seconds, and the real name in between."""
        pieces = ("SIM FOUR", "SENDS", "SIM FOUR", "SLOGANS")
        piece = pieces[int(number / enc.GROUPS_PER_S // 4) % len(pieces)]
        return enc.name_groups(0x0F04, piece, programme_type=11)[number % 4]

    one = enc.name_groups(0x0F01, "SIM ONE", programme_type=10)
    texts = ("This station is simulated", "Now: Sample Song - The Test Tones")
    accents: dict[str, Any] = {"programme_type": 14, "traffic_programme": True}
    return [
        FmStation(
            88.5e6, (440.0, 554.4, 659.3), pilot=False, power_dbfs=-30,
            rds=on_air(
                0x0F02, 1, enc.name_groups(0x0F02, "MONO SIM", programme_type=1, music=False,
                                           version_b=True),
            ),
        ),
        FmStation(
            94.9e6, (523.3, 659.3, 784.0), (1100.0,), power_dbfs=-25,
            rds=on_air(
                0x0F03, 14,
                enc.programme(
                    enc.name_groups(0x0F03, "CAFÉ SIM", **accents),
                    enc.text_groups(0x0F03, "Déjà vu, señor? Größe, čaj, Øresund", **accents),
                ),
            ),
        ),
        FmTone(99.5e6, audio_hz=[392.0, 493.9], power_dbfs=-35),
        FmStation(
            100.1e6, (440.0, 550.0, 660.0), (880.0,), power_dbfs=-18,
            rds=on_air(
                0x0F01, 10,
                *(
                    enc.programme(
                        one, enc.text_groups(0x0F01, text, flag=bool(i), programme_type=10)
                    )
                    for i, text in enumerate(texts)
                ),
            ),
        ),
        FmStation(104.3e6, (349.2, 440.0, 523.3), (700.0,), power_dbfs=-28, rds=changing),
    ]  # fmt: skip


def airband_stations() -> list[Emitter]:
    """Invented stations, clear of 121.5 MHz. Each has its own tone, so it can be told by ear."""

    def station(
        freq: float, tone: float, power: float, on: float, every: float, start: float
    ) -> Emitter:
        return Intermittent(AmTone(freq, tone, 0.6, power), on, every, start)

    return [
        station(119.1e6, 500, -32, on=2.5, every=7, start=1),
        station(124.2e6, 600, -34, on=3, every=10, start=2),
        station(124.2e6 + 25e3 / 3, 700, -38, on=4, every=13, start=3),
        station(129.425e6, 900, -45, on=1.5, every=11, start=4),
        station(134.975e6, 400, -40, on=5, every=17, start=5),
    ]
