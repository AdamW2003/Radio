"""Where to listen for weather balloons. Nothing here has a thread or touches the radio.

Sondes transmit anywhere from 400.15 to 406 MHz, and the dongle sees 2.4 MHz at a time. So a
:class:`Hunt` first listens to each part of the band for a few seconds, with the decoder running,
and then stays where the most sondes are, with all of them inside the window and none of them on the
dongle's DC spike. What counts, in this order:

1. sondes that were read,
2. sondes whose frame header was recognized, but which are too weak to be read,
3. anything else that is as wide as a sonde.

If nothing comes of 2 or 3, it goes on searching, and leaves those of 3 out for some time. A sonde
that was read is only given up after minutes of silence: it may be behind a building.

The parts are those of :mod:`radiokit.server.scanplan`, which the scanner uses, too. Time is
counted in seconds of signal, so it doesn't matter how late they are handled.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from radiokit.rs41 import BAND, Signal
from radiokit.server.scanplan import ScanBand, ScanPlan

__all__ = ["CLEAR_HZ", "LOOK_S", "SONDE_BAND", "USABLE_HZ", "Hunt", "Phase", "best_center"]

#: The band as the scanner would see it. Sondes are set in steps of 10 kHz.
SONDE_BAND = ScanBand(
    "sondes", "Weather balloons", BAND[0], BAND[1], BAND[0], 10e3, 586, "nbfm", 10e3
)
_PLAN = ScanPlan(SONDE_BAND)

#: Part of the window that is used on each side of its center. The dongle receives 1.2 MHz.
USABLE_HZ = 1.0e6
#: Least distance of a sonde from the DC spike.
CLEAR_HZ = 50e3
#: With every other sweep the windows are moved by this, so that no sonde stays behind the spike.
_SHIFT_HZ = 50e3
#: Distance of a frequency that was typed in from the center.
_BESIDE_HZ = 250e3

#: Seconds in each part of the band. A sonde sends a frame every second. The first can be missed,
#: and the last is cut off, so that at least one is left.
LOOK_S = 3
#: Seconds without reading a sonde after which the search begins again.
_SILENCE_S = 180
#: The same if nothing could be read there at all: with sondes that are too weak, and without.
_WEAK_S, _DOUBTFUL_S = 60, 15
#: How long something that turned out not to be a sonde is left out.
_IGNORE_S = 600
#: How strong something has to be to count if it was not recognized as a sonde, and in how many of
#: the seconds.
_LIKELY_DB, _LIKELY_TIMES = 3.0, 2
_SAME_HZ = 8e3

#: ``searching``: going through the band. ``staying``: where something was found. ``manual``: at a
#: frequency that was typed in, where it stays whatever happens.
Phase = Literal["searching", "staying", "manual"]

_READ, _WEAK, _LIKELY = 10_000, 100, 1


@dataclass
class _Heard:
    freq: float
    weight: int
    times: int = 1


def best_center(weights: Sequence[tuple[float, int]]) -> float:
    """Where to tune to receive the most of what is at these frequencies, by weight.

    Of equally good places, the one where the farthest is closest.
    """

    def value(center: float) -> tuple[int, float]:
        inside = [
            (abs(f - center), w) for f, w in weights if CLEAR_HZ <= abs(f - center) <= USABLE_HZ
        ]
        return sum(w for _, w in inside), -max((d for d, _ in inside), default=math.inf)

    low = min(f for f, _ in weights) - USABLE_HZ
    steps = math.ceil((max(f for f, _ in weights) + USABLE_HZ - low) / 10e3)
    return round(max((low + i * 10e3 for i in range(steps + 1)), key=value))


class Hunt:
    """One search, until it is told to stop.

    Args:
        freq: A frequency in Hz to listen to instead of searching.
    """

    def __init__(self, freq: float | None = None) -> None:
        self.freq = freq
        self.phase: Phase = "searching" if freq is None else "manual"
        #: Where the radio should be.
        self.center = self._part_center(0, 0) if freq is None else freq + _BESIDE_HZ
        #: Sweeps through the band since a sonde was last found.
        self.sweeps = 0
        self.part = 0
        self._shifted = 0
        self._seconds = 0  # in this place
        self._time = 0
        self._heard: list[_Heard] = []  # in this sweep
        self._now: list[_Heard] = []  # in this part of it
        self._ignored: list[tuple[float, int]] = []  # with the time until when
        self._deadline = 0  # while staying: in seconds of this place
        self._wanted: list[float] = []  # why it stays

    @property
    def parts(self) -> int:
        """In how many parts the band is searched."""
        return len(_PLAN.slices)

    @staticmethod
    def _part_center(part: int, shifted: int) -> float:
        return _PLAN.slices[part].center + _SHIFT_HZ * (shifted % 2)

    @property
    def window(self) -> tuple[float, float]:
        """What is searched or received, in Hz."""
        low, high = self.center - USABLE_HZ, self.center + USABLE_HZ
        if self.phase == "searching":
            low, high = _PLAN.slices[self.part].lower, _PLAN.slices[self.part].upper
        return max(low, BAND[0]), min(high, BAND[1])

    @property
    def patience_s(self) -> int | None:
        """Seconds until it searches again, if nothing is read."""
        return self._deadline - self._seconds if self.phase == "staying" else None

    def listened(
        self, read: Iterable[float], weak: Iterable[float], signals: Iterable[Signal]
    ) -> None:
        """A second has passed at :attr:`center`, which may change now.

        Args:
            read: Frequencies of the sondes that were read.
            weak: Those of sondes that were recognized, but couldn't be read.
            signals: What there is in the band, whatever it is.
        """
        self._time += 1
        self._seconds += 1
        read, weak = list(read), list(weak)
        if self.phase == "manual":
            return
        if self.phase == "staying":
            if read:
                self._deadline = self._seconds + _SILENCE_S
            elif self._seconds >= self._deadline:
                until = self._time + _IGNORE_S
                self._ignored += [(f, until) for f in self._wanted]
                self._begin_sweep()
            return
        for freq in read:
            self._note(freq, _READ)
        for freq in weak:
            self._note(freq, _WEAK)
        for signal in signals:
            if signal.snr_db >= _LIKELY_DB:
                self._note(signal.freq, _LIKELY)
        if self._seconds >= LOOK_S:
            self._end_look()

    def _note(self, freq: float, weight: int) -> None:
        for h in self._now:
            if abs(h.freq - freq) < _SAME_HZ and h.weight >= weight:
                h.times += 1
                return
            if abs(h.freq - freq) < _SAME_HZ:
                h.freq, h.weight, h.times = freq, weight, 1
                return
        self._now.append(_Heard(freq, weight))

    def _end_look(self) -> None:
        self._ignored = [(f, until) for f, until in self._ignored if until > self._time]
        for h in self._now:
            if h.weight == _LIKELY and (
                h.times < _LIKELY_TIMES
                or not BAND[0] <= h.freq <= BAND[1]
                or any(abs(h.freq - f) < _SAME_HZ for f, _ in self._ignored)
            ):
                continue
            # Windows overlap, so the same can be heard in two of them.
            same = next((o for o in self._heard if abs(o.freq - h.freq) < _SAME_HZ), None)
            if same is None:
                self._heard.append(h)
            elif h.weight > same.weight:
                same.freq, same.weight = h.freq, h.weight
        self._now, self._seconds = [], 0
        self.part += 1
        if self.part < self.parts:
            self.center = self._part_center(self.part, self._shifted)
            return
        if not self._heard:
            self.sweeps += 1
            self._begin_sweep()
            return
        self._stay()

    def _begin_sweep(self) -> None:
        self.phase, self.part, self._seconds = "searching", 0, 0
        self._shifted += 1
        self._heard, self._now = [], []
        self.center = self._part_center(0, self._shifted)

    def _stay(self) -> None:
        self.center = best_center([(h.freq, h.weight) for h in self._heard])
        inside = [h for h in self._heard if abs(h.freq - self.center) <= USABLE_HZ]
        best = max(h.weight for h in inside)
        self._wanted = [h.freq for h in inside if h.weight == _LIKELY]
        self._deadline = {_READ: _SILENCE_S, _WEAK: _WEAK_S, _LIKELY: _DOUBTFUL_S}[best]
        self.phase = "staying"
        # Interference is often as wide as a sonde, so that alone doesn't mean that one was found.
        self.sweeps = self.sweeps + 1 if best == _LIKELY else 0
