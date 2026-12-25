"""Simulated echoes with known times, for tests and ``--simulate``."""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

import numpy as np

from radiokit.dsp.types import Float64Array
from radiokit.meteors.history import Entry, History
from radiokit.meteors.transmitters import Transmitter, TransmitterKind
from radiokit.sources.synthetic import Emitter

__all__ = ["EchoTraffic", "SimulatedEcho", "amplitude_for", "echo_traffic", "simulated_past"]

EchoShape = Literal["short", "long", "head", "aircraft", "satellite", "carrier", "lightning"]

#: Power of the simulated radio's noise in 1 Hz, relative to full scale, at 256 kS/s.
_NOISE_DB_HZ = -42.0 - 10 * math.log10(256e3)
_RISE_S = 0.01


def amplitude_for(strength_db: float, noise_db_hz: float = _NOISE_DB_HZ) -> float:
    """Amplitude of a signal this far above the noise in 25 Hz."""
    return float(10 ** ((strength_db + noise_db_hz) / 20) * math.sqrt(25.0))


@dataclass(frozen=True)
class SimulatedEcho:
    """One echo.

    Attributes:
        shape: How its strength and frequency change.
        start_s: When it begins.
        length_s: How long it lasts, down to a hundredth of its greatest strength for trails.
        strength_db: Greatest strength over the noise in 25 Hz.
        shift_hz: Distance from the carrier: of a trail always, of a head echo at its end, of an
            aircraft or satellite in the middle.
        sweep_hz: How far the frequency moves meanwhile (head echoes, aircraft, satellites).
    """

    shape: EchoShape
    start_s: float
    length_s: float
    strength_db: float
    shift_hz: float = 0.0
    sweep_hz: float = 0.0

    def envelope(self, t: Float64Array) -> Float64Array:
        """Amplitude between 0 and 1 at ``t`` seconds after the start."""
        inside = (t >= 0) & (t < self.length_s)
        rise = np.clip(t / min(_RISE_S, self.length_s / 4), 0, 1)
        if self.shape == "short":  # a trail that spreads: fades evenly from the start
            level = np.exp(-math.log(10) * t / self.length_s)
        elif self.shape == "long":  # stays strong while it flickers, and then fades
            fading = 0.75 + 0.25 * np.cos(2 * np.pi * 1.7 * t)
            level = fading * np.exp(-math.log(10) * np.clip(t / self.length_s - 0.5, 0, 1) * 2)
            rise = np.clip(t / min(0.15, self.length_s / 4), 0, 1)
        elif self.shape in ("aircraft", "satellite"):
            level = np.sin(np.pi * np.clip(t / self.length_s, 0, 1)) ** 0.5
        else:
            level = np.ones_like(t)
        return np.asarray(np.where(inside, level * rise, 0.0))

    def cycles(self, t: Float64Array) -> Float64Array:
        """Phase in turns at ``t`` seconds after the start."""
        if self.shape == "head":
            return np.asarray(
                (self.shift_hz - self.sweep_hz) * t + self.sweep_hz / self.length_s * t**2 / 2
            )
        if self.shape in ("aircraft", "satellite"):
            # Falls slowly, quickly at the closest point, and slowly again.
            middle = t - self.length_s / 2
            pace = self.length_s / (4 if self.shape == "satellite" else 1.5)
            curve = pace * np.sqrt(1 + (middle / pace) ** 2)
            return np.asarray(self.shift_hz * t - self.sweep_hz / 2 * curve)
        return np.asarray(self.shift_hz * t)

    def signal(self, t: Float64Array) -> np.ndarray:
        """Its complex signal at these times, before the strength is applied."""
        since = t - self.start_s
        if self.shape == "lightning":  # a burst of short pulses: all frequencies at once
            inside = (since >= 0) & (since < self.length_s)
            return np.asarray(inside & ((since * 97.0) % 1.0 < 0.004), dtype=np.complex128) * 60
        return np.asarray(self.envelope(since) * np.exp(2j * np.pi * self.cycles(since)))


@dataclass
class EchoTraffic(Emitter):
    """Echoes of a transmitter at ``freq``, repeated every ``period_s`` seconds.

    With ``kind="fm"`` it is a broadcast station with music (two tones) instead of a carrier.
    """

    freq: float
    echoes: Sequence[SimulatedEcho]
    period_s: float = math.inf
    noise_db_hz: float = _NOISE_DB_HZ
    power_dbfs: float = 0.0
    bandwidth: float = 16e3
    kind: TransmitterKind = "carrier"
    _amplitudes: list[float] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._amplitudes = [amplitude_for(e.strength_db, self.noise_db_hz) for e in self.echoes]

    def baseband(self, t: Float64Array) -> np.ndarray:
        out = np.zeros(t.size, dtype=np.complex128)
        if not t.size:
            return out
        rounds = [0]
        if math.isfinite(self.period_s):
            rounds = list(range(int(t[0] // self.period_s), int(t[-1] // self.period_s) + 1))
        for n in rounds:
            now = t - n * self.period_s if n else t
            for echo, amplitude in zip(self.echoes, self._amplitudes, strict=True):
                if echo.start_s <= now[-1] and echo.start_s + echo.length_s >= now[0]:
                    out += amplitude * echo.signal(now)
        if self.kind == "fm" and out.any():
            music = 45.0 * np.sin(2 * np.pi * 800 * t) + 12.0 * np.sin(2 * np.pi * 2900 * t)
            out *= np.exp(1j * music)
        return out


#: Two minutes with one of everything.
_TRAFFIC = (
    SimulatedEcho("short", 6.0, 0.4, 24, shift_hz=-12),
    SimulatedEcho("short", 11.0, 0.15, 23, shift_hz=20),
    SimulatedEcho("long", 15.0, 4.0, 32, shift_hz=15),
    SimulatedEcho("head", 26.0, 0.35, 36, shift_hz=10, sweep_hz=-1500),
    SimulatedEcho("short", 26.35, 0.9, 30, shift_hz=10),
    SimulatedEcho("short", 33.0, 0.6, 21, shift_hz=-25),
    SimulatedEcho("aircraft", 40.0, 30.0, 18, shift_hz=60, sweep_hz=320),
    SimulatedEcho("short", 52.0, 0.5, 26, shift_hz=-150),
    SimulatedEcho("satellite", 78.0, 9.0, 20, shift_hz=300, sweep_hz=3000),
    SimulatedEcho("lightning", 94.0, 0.3, 30),
    SimulatedEcho("long", 99.0, 8.0, 27, shift_hz=-8),
    SimulatedEcho("short", 113.0, 0.25, 23, shift_hz=5),
)


#: A broadcast station must be much stronger to be heard, because its power is spread.
_BROADCAST = tuple(
    replace(echo, strength_db=echo.strength_db + 16, shift_hz=0.0)
    for echo in _TRAFFIC
    if echo.shape in ("short", "long", "lightning")
)


def echo_traffic(freq: float, kind: TransmitterKind = "carrier") -> EchoTraffic:
    """The echoes that the simulated radio receives of a transmitter at ``freq``."""
    if kind == "fm":
        return EchoTraffic(freq, _BROADCAST, period_s=120.0, kind="fm", bandwidth=150e3)
    return EchoTraffic(freq, _TRAFFIC, period_s=120.0)


#: Days of invented history, for trying out what takes weeks to receive.
_PAST_DAYS = 45


def simulated_past(history: History, target: Transmitter, now: float) -> None:
    """Fill a history, which must be one in memory, with echoes that never were.

    There are more in the morning than in the evening, there is one night with many, and there are
    gaps of several lengths.
    """
    if history.path is not None:
        raise ValueError("simulated echoes don't belong in the history of real ones")
    rng = np.random.default_rng(5)
    begin = (int(now) // 3600 - 24 * _PAST_DAYS) * 3600
    entries: list[Entry] = []
    listening: tuple[int, float] | None = None
    for hour in range(24 * _PAST_DAYS + 1):
        start = begin + 3600.0 * hour
        day = hour // 24
        # Switched off for two days, for some afternoons, and for part of an hour now and then.
        local = dt.datetime.fromtimestamp(start).hour
        off = day in (17, 18) or (day % 6 == 2 and 13 <= local < 19)
        length = 3600.0 if hour % 31 else 1500.0
        length = min(length, now - 120 - start)
        if off or length <= 0:
            listening = None
            continue
        if listening is None or abs(listening[1] - start) > 1:
            number = history.begin(target.freq, target.kind, target.name, start)
        else:
            number = listening[0]
        history.extend(number, start + length)
        listening = (number, start + length)
        rate = 13 + 9 * math.cos((local - 5.5) / 24 * 2 * math.pi)
        rate += 34 * math.exp(-(((hour - 24 * (_PAST_DAYS - 11)) / 9) ** 2))
        times = np.sort(rng.uniform(start, start + length, rng.poisson(rate * length / 3600)))
        entries += [_invented(rng, float(t)) for t in times]
    history.add_many(target.freq, entries)


def _invented(rng: np.random.Generator, when: float) -> Entry:
    kind, length, reason = "short", float(rng.uniform(0.1, 1.5)), "Simulated: a short trail."
    draw = rng.random()
    if draw > 0.93:
        kind, length, reason = "moving", float(rng.uniform(5, 40)), "Simulated: an aircraft."
    elif draw > 0.83:
        kind, length, reason = "long", float(rng.uniform(2, 15)), "Simulated: a long trail."
    return Entry(
        time=round(when, 3),
        length_s=round(length, 2),
        peak_db=round(float(rng.exponential(6) + 10), 1),
        shift_hz=round(float(rng.normal(5, 15)), 1),
        drift_hz_s=None,
        width_hz=None,
        decay_db_s=None,
        sweep_hz=None,
        sweep_s=0.0,
        type=kind,
        reason=reason,
        probable=kind != "moving",
    )
