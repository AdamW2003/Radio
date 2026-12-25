"""Find echoes of an FM broadcast station, where there is no suitable beacon.

The station's signal fills a wide channel and changes all the time, so there is no carrier to look
for. Instead, the power in the channel is watched: it rises when the station is heard. This only
works on a frequency where nothing else is received. It is also less certain: the shift in frequency
can't be measured, and anything that makes the channel louder looks the same.
"""

from __future__ import annotations

from collections import deque

import numpy as np
from scipy import signal

from radiokit.dsp.types import ComplexArray, Float64Array
from radiokit.meteors.detector import MAX_ECHO_S, ROW_BINS, ROW_S, Row, as_row
from radiokit.meteors.echo import REFERENCE_HZ, Echo
from radiokit.meteors.measure import db, thin

__all__ = ["CHANNEL_HZ", "BroadcastDetector"]

#: How much of the channel is used, on both sides of the station's frequency.
CHANNEL_HZ = 50e3
_RATE = 128e3
#: The power is measured this often: every 4 ms.
_STEP = 512
_STEP_S = _STEP / _RATE
#: Steps that are handled together, as many as a row of the display covers.
_BATCH = round(ROW_S / _STEP_S)
#: An echo starts when the mean of so many steps rises by this part of the noise...
_AVERAGE = 8
_START = 0.12
#: ...and ends after it was below this for so many steps.
_FOLLOW = 0.05
_HANG = round(0.6 / _STEP_S)
#: One step counts for at most this many times the noise, so that a click weighs little.
_CLIP = 3.0
#: An echo must be there in at least this many steps by itself, so that a click isn't one.
_LEAST = round(0.05 / _STEP_S)
_LEARN = round(3.0 / _STEP_S)
_NOISE_S = 20.0


class BroadcastDetector:
    """The :class:`~radiokit.meteors.detector.Detector` for an FM broadcast station."""

    rate = _RATE
    half_width_hz = CHANNEL_HZ

    def __init__(self) -> None:
        self.rows: deque[Row] = deque(maxlen=256)
        self._position = 0
        self._noise: float | None = None
        self._spectrum: Float64Array | None = None
        self._pending: ComplexArray = np.zeros(0, dtype=np.complex64)
        self._window = signal.get_window("hann", ROW_BINS)
        self._restart()

    def _restart(self) -> None:
        self._pending = self._pending[:0]
        self._learning: list[Float64Array] = []
        #: Power of every step since a little before the echo that is going on.
        self._power: list[float] = []
        self._power_from = self._position // _STEP
        self._began: int | None = None
        self._last = 0

    @property
    def position_s(self) -> float:
        return self._position / _RATE

    @property
    def ready(self) -> bool:
        return self._noise is not None

    @property
    def noise_db(self) -> float | None:
        return None if self._noise is None else db(self._noise / (2 * CHANNEL_HZ))

    @property
    def following(self) -> int:
        return int(self._began is not None)

    def process(self, samples: ComplexArray) -> list[Echo]:
        self._position += samples.size
        self._pending = np.concatenate([self._pending, samples])
        found: list[Echo] = []
        size = _BATCH * _STEP
        while self._pending.size >= size:
            piece, self._pending = self._pending[:size], self._pending[size:]
            strength = np.abs(piece.reshape(_BATCH, _STEP)) ** 2
            power = np.asarray(np.mean(strength, axis=1, dtype=np.float64))
            self._show(piece)
            found += self._analyze(power)
        return found

    def skip(self, lost: int) -> list[Echo]:
        found = self.flush()
        self._position += lost
        self._restart()
        return found

    def flush(self) -> list[Echo]:
        return self._end() if self._began is not None else []

    def _show(self, piece: ComplexArray) -> None:
        """A row for the display. The channel isn't analyzed any further."""
        frames = piece[: piece.size // ROW_BINS * ROW_BINS].reshape(-1, ROW_BINS) * self._window
        power = np.mean(np.abs(np.fft.fftshift(np.fft.fft(frames, axis=1), axes=1)) ** 2, axis=0)
        inside = np.linspace(-CHANNEL_HZ, CHANNEL_HZ, ROW_BINS) / _RATE * ROW_BINS + ROW_BINS // 2
        level = np.interp(inside, np.arange(ROW_BINS), power)
        if self._spectrum is None:
            self._spectrum = np.asarray(level)
        elif self._began is None:
            self._spectrum += 0.05 * (np.minimum(level, 3 * self._spectrum) - self._spectrum)
        ended = (self._position - self._pending.size) / _RATE
        self.rows.append(as_row(ended, level / np.maximum(self._spectrum, 1e-30)))

    def _analyze(self, power: Float64Array) -> list[Echo]:
        if self._noise is None:
            self._learning.append(power)
            if sum(p.size for p in self._learning) >= _LEARN:
                self._noise = float(np.median(np.concatenate(self._learning)))
                self._learning = []
            self._power_from += power.size
            return []
        found: list[Echo] = []
        first = self._power_from + len(self._power)
        for i, value in enumerate(power):
            step = first + i
            self._power.append(float(value))
            recent = self._power[-_AVERAGE:]
            rise = sum(min(v / self._noise, _CLIP * 10) for v in recent) / len(recent) - 1
            above = sorted(v / self._noise - 1 for v in recent)
            if self._began is None:
                # Most of the steps must be louder: a click is only in one or two of them.
                if len(recent) == _AVERAGE and rise > _START and above[2] > _FOLLOW:
                    self._began = step - _AVERAGE + 1
                    self._last = step
            elif rise > _FOLLOW:
                self._last = step
            if self._began is not None and (
                step - self._last > _HANG or (step - self._began) * _STEP_S > MAX_ECHO_S
            ):
                found += self._end()
        if self._began is None:
            change = float(np.mean(np.minimum(power / self._noise, _CLIP))) - 1
            self._noise *= 1 + change * power.size * _STEP_S / _NOISE_S
            drop = max(0, len(self._power) - _BATCH * 2)
            del self._power[:drop]
            self._power_from += drop
        return found

    def _end(self) -> list[Echo]:
        assert self._noise is not None and self._began is not None
        began, self._began = self._began - self._power_from, None
        last = self._last - self._power_from
        rise = np.array(self._power) / self._noise - 1
        if (last - began) * _STEP_S >= MAX_ECHO_S - 1:  # this is how it is from now on
            self._noise = float(np.median(self._power[-_LEARN:]))
        inside = rise[began : last + 1]
        peak = float(np.max(np.convolve(inside, np.ones(3) / 3, mode="same")))
        high = np.flatnonzero(inside > max(_START, peak / 4))
        if high.size < _LEAST:
            return []
        start = began + int(high[0])
        stop = began + int(np.flatnonzero(inside > max(_FOLLOW * 2, peak / 100))[-1]) + 1
        at = np.arange(rise.size) * _STEP_S
        # As if it were a carrier, so that strengths compare with those of other transmitters.
        noise = REFERENCE_HZ / (2 * CHANNEL_HZ)
        strength = np.array([db(max(r, 1e-3) / noise) for r in rise])
        curve, curve_from, curve_step = thin(
            at, strength, start * _STEP_S - 0.4, stop * _STEP_S + 0.4
        )
        return [
            Echo(
                start_s=(self._power_from + start) * _STEP_S,
                length_s=(stop - start) * _STEP_S,
                peak_db=db(peak / noise),
                curve=curve,
                curve_start_s=curve_from - start * _STEP_S,
                curve_step_s=curve_step,
            )
        ]
