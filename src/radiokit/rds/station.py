"""What a station says about itself, put together from its groups.

A name comes in four parts of two letters, a text in up to sixteen of four. Parts can be lost, and
nothing marks where a new name begins. So these rules decide what is shown:

* **A group only counts if it says which station it is from** (the PI code in block 1, or in block 3
  of some). A new code is believed when it comes twice in a row, and then everything known is
  forgotten. Groups with another code are ignored until then, so two stations never mix.
* **A name is shown after two complete rounds**: all four parts, and after that all four again, the
  same. Only blocks without any error count. If a part differs from before, a new name has begun,
  and everything starts over. So the parts of two names can't mix either: if some came from an old
  name and some from a new one, the second round doesn't agree with the first.
* **Names that keep changing.** The name should stay the same, but many stations send slogans or
  titles in its place, a few seconds each. Then each piece that is confirmed is a name as far as
  anybody can tell. If parts have changed several times within half a minute, the station is marked
  as one that does this, and the piece that came most often, if one stands out, is taken for the
  name.
* **A text is shown when it is complete**: with its end mark, all 64 characters, or two rounds of
  the same length, with nothing lost between the end of a round and the beginning of the next. A
  part that had to be repaired must come twice.
* **Flags and the type of programme** must be the same twice in a row.

All of it is what somebody's transmitter claims. The clock in particular is often wrong.

Reference: NRSC-4 (1998), which contains EN 50067:1998, section 3, and annex G for dates.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter, deque
from typing import Generic, TypeVar

from radiokit.rds.framing import Block, Group
from radiokit.rds.text import decode

__all__ = ["Station"]

#: Changes of name within so many seconds that make it a text and not a name.
_CHANGES, _CHANGES_WITHIN_S = 3, 30.0
#: A piece stands out if it was confirmed at least so often, and is so much of all that was.
_STANDS_OUT, _SHARE = 3, 0.4
#: Different pieces that are counted.
_MAX_PIECES = 50
#: An old text stays while a new one is received, but not longer than this. The standard would have
#: it cleared at once, but some stations announce a new text each time they repeat the old one.
_KEEP_TEXT_S = 10.0

_END_OF_TEXT = 0x0D

#: More than one group, which takes 88 ms.
_GAP_S = 0.13

T = TypeVar("T")


class _Twice(Generic[T]):
    """A value that is believed when it has come twice in a row."""

    def __init__(self) -> None:
        self.value: T | None = None
        self._last: T | None = None

    def see(self, value: T) -> None:
        if value == self._last:
            self.value = value
        self._last = value


class _Name:
    """The station's name (PS): 8 characters in 4 parts."""

    def __init__(self) -> None:
        self.latest: str | None = None
        self._first: dict[int, int] = {}
        self._again: set[int] = set()
        self._changed: deque[float] = deque(maxlen=_CHANGES)
        self._pieces: Counter[str] = Counter()

    def see(self, part: int, data: int, now: float) -> None:
        before = self._first.get(part)
        if before is not None and before != data:
            self._changed.append(now)
            self._first, self._again = {}, set()
        if len(self._first) == 4:
            self._again.add(part)
        self._first[part] = data
        if len(self._again) == 4:
            self._again = set()
            name = decode(b"".join(self._first[i].to_bytes(2, "big") for i in range(4))).strip()
            if name:
                self.latest = name
                if name in self._pieces or len(self._pieces) < _MAX_PIECES:
                    self._pieces[name] += 1

    def changes(self, now: float) -> bool:
        return len(self._changed) == _CHANGES and now - self._changed[0] <= _CHANGES_WITHIN_S

    def best(self, now: float) -> str | None:
        if self.changes(now) and self._pieces:
            ((name, count),) = self._pieces.most_common(1)
            if count >= _STANDS_OUT and count >= _SHARE * self._pieces.total():
                return name
        return self.latest


class _Text:
    """The radio text (RT): up to 64 characters in 16 parts, or 32 in the rarer version B."""

    def __init__(self) -> None:
        self.shown: str | None = None
        self._kind: tuple[bool, bool] | None = None  # version B, and the flag that marks a new text
        self._until: float | None = None  # when the text shown is too old
        self._clear()

    def _clear(self) -> None:
        self._parts: dict[int, bytes] = {}
        self._doubtful: dict[int, bytes] = {}
        self._length = 0  # parts in the round before, if that is known
        self._missed = False  # something, since the last part
        self._highest = self._last = -1  # part in this round, and the one before

    def miss(self) -> None:
        """A part may have been lost."""
        self._missed = True

    def see(self, kind: tuple[bool, bool], part: int, data: bytes, sure: bool, now: float) -> None:
        if kind != self._kind:
            if self._kind is not None and self.shown is not None:
                self._until = now + _KEEP_TEXT_S
            self._kind = kind
            self._clear()
        differs = self._parts.get(part, data) != data
        if not sure and (differs or self._doubtful.get(part) != data):
            self._doubtful[part] = data
            self.miss()
            return
        if differs:
            self._clear()  # a new text, though the flag doesn't say so
        self._parts[part] = data
        if part == 0 != self._last:  # (some stations send each part twice)
            whole, self._highest = 0 if self._missed else self._highest + 1, 0
            if whole and whole == self._length:
                self._show(whole)
            self._length = whole
        self._highest, self._last, self._missed = max(self._highest, part), part, False
        ends = [i for i, some in self._parts.items() if _END_OF_TEXT in some]
        if ends:
            self._show(min(ends) + 1)
        elif len(self._parts) == 16:
            self._show(16)

    def _show(self, parts: int) -> None:
        if any(i not in self._parts for i in range(parts)):
            return
        data = b"".join(self._parts[i] for i in range(parts))
        text = " ".join(decode(data.split(bytes([_END_OF_TEXT]))[0]).split())
        self.shown, self._until = text or None, None

    def current(self, now: float) -> str | None:
        return None if self._until is not None and now > self._until else self.shown


class Station:
    """Everything known about the station on one frequency.

    Attributes:
        pi: The code of the programme, 16 bits, or ``None`` if not known yet.
        clock: Local time as the station sends it. Often wrong.
    """

    def __init__(self) -> None:
        self._now = 0.0
        self._pi: _Twice[int] = _Twice()
        self._forget(None)

    def _forget(self, pi: int | None) -> None:
        """Begin with another programme."""
        self.pi = pi
        self.clock: dt.datetime | None = None
        self._type: _Twice[int] = _Twice()
        self._traffic_programme: _Twice[bool] = _Twice()
        self._announcement: _Twice[bool] = _Twice()
        self._music: _Twice[bool] = _Twice()
        self._name, self._text = _Name(), _Text()

    @property
    def name(self) -> str | None:
        """Up to 8 characters, once confirmed."""
        return self._name.best(self._now)

    @property
    def name_changes(self) -> bool:
        """The station sends changing text in place of its name."""
        return self._name.changes(self._now)

    @property
    def text(self) -> str | None:
        """The radio text."""
        return self._text.current(self._now)

    @property
    def programme_type(self) -> int | None:
        """0 to 31. What it means depends on the region; see :mod:`radiokit.rds.text`."""
        return self._type.value

    @property
    def traffic_programme(self) -> bool | None:
        """It has traffic announcements at times."""
        return self._traffic_programme.value

    @property
    def traffic_announcement(self) -> bool | None:
        """There is one now."""
        return self._announcement.value

    @property
    def music(self) -> bool | None:
        """Music, or else speech. Many stations always say music."""
        return self._music.value

    def update(self, group: Group, now: float) -> None:
        """Take in a group that ended at the time ``now``, in seconds."""
        if now - self._now > _GAP_S:
            self._text.miss()
        self._now = now
        one, two, three, four = group.blocks
        if not self._is_from_here(one, three if group.second_pi else None) or two is None:
            self._text.miss()
            return
        kind, version_b = two.data >> 12, bool(two.data >> 11 & 1)
        if not two.repaired:
            self._traffic_programme.see(bool(two.data >> 10 & 1))
            self._type.see(two.data >> 5 & 31)
            if kind == 0 or (kind == 15 and version_b):
                self._announcement.see(bool(two.data >> 4 & 1))
                self._music.see(bool(two.data >> 3 & 1))
            if kind == 0 and four is not None and not four.repaired:
                self._name.see(two.data & 3, four.data, now)
        if kind == 2:
            self._see_text(two, version_b, three, four, now)
        elif kind == 4 and not version_b:
            self._see_clock(two, three, four)

    def _is_from_here(self, *blocks: Block | None) -> bool:
        """Whether one of these blocks has the station's code. Learns it, too."""
        codes = [b for b in blocks if b is not None]
        if self.pi is not None and any(b.data == self.pi for b in codes):
            self._pi.see(self.pi)
            return True
        clean = [b.data for b in codes if not b.repaired]
        if not clean:
            return False
        self._pi.see(clean[0])
        if self._pi.value in (None, self.pi):
            return False
        self._forget(self._pi.value)
        return True

    def _see_text(
        self, two: Block, version_b: bool, three: Block | None, four: Block | None, now: float
    ) -> None:
        blocks = [four] if version_b else [three, four]
        if any(b is None for b in blocks):
            self._text.miss()
            return
        known = [b for b in blocks if b is not None]
        data = b"".join(b.data.to_bytes(2, "big") for b in known)
        sure = not any(b.repaired for b in [two, *known])
        self._text.see((version_b, bool(two.data >> 4 & 1)), two.data & 15, data, sure, now)

    def _see_clock(self, two: Block, three: Block | None, four: Block | None) -> None:
        if three is None or four is None or any(b.repaired for b in (two, three, four)):
            return
        day = (two.data & 3) << 15 | three.data >> 1
        hour = (three.data & 1) << 4 | four.data >> 12
        minute = four.data >> 6 & 63
        half_hours = four.data & 31
        if hour > 23 or minute > 59 or half_hours > 28 or day == 0:
            return
        zone = dt.timezone(dt.timedelta(minutes=(-30 if four.data & 32 else 30) * half_hours))
        # Day 0 of the Modified Julian Date is 17 November 1858.
        utc = dt.datetime(1858, 11, 17, hour, minute, tzinfo=dt.UTC) + dt.timedelta(days=day)
        self.clock = utc.astimezone(zone)
