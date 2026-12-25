"""What is known about one echo."""

from __future__ import annotations

from dataclasses import dataclass, field

__all__ = ["PICTURE_DB", "PICTURE_FLOOR_DB", "REFERENCE_HZ", "Echo", "Picture"]

#: Bandwidth of the noise that strengths refer to.
REFERENCE_HZ = 25.0
#: Each step in a picture is so many dB, above this level. 0 dB is the noise.
PICTURE_DB = 0.2
PICTURE_FLOOR_DB = -5.0


@dataclass(frozen=True)
class Picture:
    """A small spectrum of an echo over time.

    Attributes:
        data: One byte per frequency and time: a row for each time, from the lowest frequency.
        width: Frequencies in a row.
        low_hz, high_hz: The first and last of them, from the carrier.
        start_s: Time of the first row relative to the start of the echo; negative.
        step_s: From one row to the next.
    """

    data: bytes
    width: int
    low_hz: float
    high_hz: float
    start_s: float
    step_s: float


@dataclass(frozen=True)
class Echo:
    """An echo as it was received. Nothing here is a guess about what caused it.

    Attributes:
        start_s: When it began, in seconds of the stream.
        length_s: How long it could be followed.
        peak_db: Greatest strength over the noise in 25 Hz.
        shift_hz: Its mean distance from the carrier's nominal frequency, or ``None`` for a
            broadcast station, where it can't be measured.
        drift_hz_s: How fast that changed, or ``None`` if it was too short to tell.
        width_hz: Bandwidth at half its strength.
        decay_db_s: How fast it faded after its peak, or ``None`` if it didn't fade evenly.
        sweep_hz: How far its frequency rushed at the beginning, or ``None`` if it didn't.
        sweep_s: How long that took.
        smooth: How much of the change in frequency is an even drift, from 0 to 1.
        at_once: On how many frequencies something began at the same moment, including this.
        disturbed: The part of its time in which the whole band was louder, from 0 to 1.
        overloaded: Whether the receiver was overloaded meanwhile.
        line_db: How far a steady signal on its frequency is above the noise.
        path: Seconds since the start and the shift then, for up to 60 moments.
        curve: Strength over the noise in dB, every :attr:`curve_step_s` from :attr:`curve_start_s`.
        curve_start_s: Relative to :attr:`start_s`; negative.
        curve_step_s: Seconds from one value to the next.
        picture: Its spectrum, if there is something to be seen in it.
    """

    start_s: float
    length_s: float
    peak_db: float
    shift_hz: float | None = None
    drift_hz_s: float | None = None
    width_hz: float | None = None
    decay_db_s: float | None = None
    sweep_hz: float | None = None
    sweep_s: float = 0.0
    smooth: float = 0.0
    at_once: int = 1
    disturbed: float = 0.0
    overloaded: bool = False
    line_db: float = 0.0
    path: tuple[tuple[float, float], ...] = field(default=(), repr=False)
    curve: tuple[float, ...] = field(default=(), repr=False)
    curve_start_s: float = 0.0
    curve_step_s: float = 0.0
    picture: Picture | None = field(default=None, repr=False)

    @property
    def end_s(self) -> float:
        return self.start_s + self.length_s
