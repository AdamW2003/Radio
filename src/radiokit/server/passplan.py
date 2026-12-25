"""Which passes to receive when several satellites want the one radio at the same time."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass

__all__ = ["Wish", "choose"]


@dataclass(frozen=True)
class Wish:
    """A pass that should be received.

    Attributes:
        rank: Place of its satellite in the user's order; 0 is the most important.
        requested: The user asked for this very pass, instead of for all of a satellite's.
        active: It is being received already.
    """

    id: str
    start: dt.datetime
    end: dt.datetime
    rank: int
    requested: bool = False
    active: bool = False

    def overlaps(self, other: Wish) -> bool:
        """Whether both would need the radio at the same time."""
        return self.start < other.end and other.start < self.end


def choose(wishes: Iterable[Wish]) -> dict[str, Wish | None]:
    """For each wish what is in its way, or ``None`` if it will be received.

    What is being received is finished. Then come those the user asked for, and then the user's
    order of the satellites decides. A pass that isn't received itself is in nobody's way.
    """
    out: dict[str, Wish | None] = {}
    chosen: list[Wish] = []
    for wish in sorted(wishes, key=lambda w: (not w.active, not w.requested, w.rank, w.start)):
        out[wish.id] = next((c for c in chosen if c.overlaps(wish)), None)
        if out[wish.id] is None:
            chosen.append(wish)
    return out
