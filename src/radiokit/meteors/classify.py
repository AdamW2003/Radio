"""What probably caused an echo, and why it seems so.

This is inferred from what was received, and it can be wrong. The rules use speeds instead of
frequencies, so that they are the same for all transmitters: a reflection whose path gets longer by
one wavelength per second is shifted by 1 Hz.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Literal

import numpy as np

from radiokit.meteors.detector import MAX_ECHO_S
from radiokit.meteors.echo import Echo
from radiokit.meteors.transmitters import TransmitterKind

__all__ = ["PROBABLE", "EchoKind", "Judge", "Verdict"]

EchoKind = Literal["short", "long", "head", "moving", "interference", "unclear"]

#: The kinds that count as probable meteors.
PROBABLE: frozenset[EchoKind] = frozenset(("short", "long", "head"))

_LIGHT_M_S = 299_792_458.0
#: Trails that last longer than this are called long.
LONG_S = 2.0
#: A trail drifts with the wind up there. Its speed along the path hardly changes by more than this.
_WIND_M_S = 100.0
#: Anything that changes its speed faster than this isn't an aircraft or a satellite, in m/s².
_METEOR_M_S2 = 2000.0
#: A trail isn't further from the usual frequency than this, in m/s.
_NEAR_M_S = 300.0
#: How wrong the frequency of a dongle may be, before enough trails have shown it.
_ERROR = 3e-6
#: Shorter echoes say nothing.
_TOO_SHORT_S = 0.05
_LONGEST_TRAIL_S = 100.0
#: At a broadcast station's frequency, an aircraft can't be told from a trail that lasts longer.
_LONGEST_FM_S = 10.0


@dataclass(frozen=True)
class Verdict:
    """A probable cause, with the reason in plain words."""

    kind: EchoKind
    reason: str

    @property
    def probable_meteor(self) -> bool:
        return self.kind in PROBABLE


class Judge:
    """Infers causes of echoes of one transmitter.

    It learns how wrong the receiver's frequency is from the echoes that are clearly trails. If
    that changes, as with another correction, enough trails in a row at a new place show it.
    """

    #: From this many trails on, their usual shift counts.
    ENOUGH = 8

    def __init__(self, freq: float, kind: TransmitterKind = "carrier") -> None:
        self._metres = _LIGHT_M_S / freq
        self._freq = freq
        self._kind = kind
        self._trails: deque[float] = deque(maxlen=50)
        self._elsewhere: list[float] = []

    @property
    def usual_shift_hz(self) -> float | None:
        """Where trails usually are, or ``None`` while there were too few."""
        if len(self._trails) < self.ENOUGH:
            return None
        return float(np.median(self._trails))

    def judge(self, echo: Echo) -> Verdict:
        """The most probable cause of ``echo``."""
        verdict = self._judge_broadcast(echo) if self._kind == "fm" else self._judge(echo)
        if verdict.kind in ("short", "long") and echo.shift_hz is not None:
            self._trails.append(echo.shift_hz)
            self._elsewhere.clear()
        elif self.usual_shift_hz is not None and self._moved(echo):
            self._trails = deque(self._elsewhere, maxlen=self._trails.maxlen)
            self._elsewhere.clear()
            verdict = self._judge(echo)
        return verdict

    def _moved(self, echo: Echo) -> bool:
        """Whether trails are somewhere else now: this and the last ones agree about it."""
        shift, beside = echo.shift_hz, _NEAR_M_S / self._metres
        if shift is None or abs(shift) > _ERROR * self._freq + beside:
            return False  # it wasn't a trail before enough had been heard, either
        if self._disturbed(echo) or echo.sweep_hz or not _TOO_SHORT_S <= echo.length_s < LONG_S:
            return False
        self._elsewhere = [s for s in self._elsewhere if abs(s - shift) <= beside]
        self._elsewhere.append(shift)
        return len(self._elsewhere) >= self.ENOUGH

    def _disturbed(self, echo: Echo) -> Verdict | None:
        if echo.at_once >= 3:
            return Verdict(
                "interference", f"Began on {echo.at_once} frequencies at the same moment."
            )
        if echo.disturbed > 0.3:
            return Verdict("interference", "The whole band got louder at the same time.")
        if echo.length_s >= MAX_ECHO_S:
            return Verdict("interference", "It didn't end: a steady signal, not an echo.")
        if echo.overloaded:
            return Verdict("unclear", "The receiver was overloaded.")
        return None

    def _judge(self, echo: Echo) -> Verdict:
        disturbed = self._disturbed(echo)
        if disturbed is not None:
            return disturbed
        shift = echo.shift_hz or 0.0
        if echo.sweep_hz is not None and echo.sweep_s > 0:
            pace = abs(echo.sweep_hz) / echo.sweep_s * self._metres
            if pace >= _METEOR_M_S2:
                return Verdict(
                    "head",
                    f"Its frequency rushed by {abs(echo.sweep_hz):.0f} Hz in {echo.sweep_s:.2f} s. "
                    "Only the meteor itself is that fast.",
                )
        length = echo.length_s
        change = abs(echo.drift_hz_s or 0.0) * length
        off, usual = self._distance(shift)
        if length >= LONG_S and change * self._metres > _WIND_M_S and echo.smooth > 0.7:
            return Verdict(
                "moving",
                f"Its frequency slid steadily by {change:.0f} Hz in {length:.0f} s, as that of an "
                "aircraft or satellite does.",
            )
        if off * self._metres > _NEAR_M_S:
            if length >= LONG_S:
                return Verdict(
                    "moving",
                    f"It stayed {off:.0f} Hz beside {usual}. A trail doesn't move that fast.",
                )
            return Verdict("unclear", f"It was {off:.0f} Hz beside {usual}.")
        if echo.width_hz is not None and length > 0.5 and echo.width_hz * self._metres > 400:
            return Verdict("unclear", f"With {echo.width_hz:.0f} Hz it was wider than a trail's.")
        if length < _TOO_SHORT_S:
            return Verdict("unclear", "Too short to say anything.")
        if length > _LONGEST_TRAIL_S:
            return Verdict("unclear", "Longer than nearly all trails.")
        if echo.line_db > 6 and length >= LONG_S:
            return Verdict(
                "unclear",
                "There is a steady signal on this frequency, which may have got stronger.",
            )
        if length < LONG_S:
            fading = ""
            if echo.decay_db_s is not None:
                fading = f", and faded evenly by {echo.decay_db_s:.0f} dB per second"
            return Verdict("short", f"Short, near {usual}{fading}.")
        return Verdict("long", f"Its frequency stayed near {usual} for {length:.0f} s.")

    def _distance(self, shift: float) -> tuple[float, str]:
        """How far it is from where trails are expected, and what that is called."""
        usual = self.usual_shift_hz
        if usual is not None:
            return abs(shift - usual), "the frequency of most trails"
        return max(0.0, abs(shift) - _ERROR * self._freq), "the transmitter's frequency"

    def _judge_broadcast(self, echo: Echo) -> Verdict:
        disturbed = self._disturbed(echo)
        if disturbed is not None:
            return disturbed
        unsure = "At a broadcast station, a shift in frequency can't be measured."
        if echo.length_s < 0.08:
            return Verdict("unclear", "Too short to tell from a click.")
        if echo.length_s < LONG_S:
            return Verdict("short", f"The station was heard for a moment. {unsure}")
        if echo.length_s < _LONGEST_FM_S:
            return Verdict("long", f"The station was heard for a few seconds. {unsure}")
        return Verdict(
            "unclear",
            "The station was heard for long: a long trail, an aircraft, or good conditions for "
            "distant reception.",
        )
