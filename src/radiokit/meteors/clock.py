"""When was a sample received?"""

from __future__ import annotations

from collections import deque

__all__ = ["StreamClock"]


class StreamClock:
    """Turns seconds of a stream into Unix time.

    Samples can only arrive late, never early. So of the recent blocks, the one that arrived with
    the least delay tells best when the stream began. Looking only at recent blocks follows the
    slightly wrong pace of the dongle's clock, and corrections of the computer's clock.
    """

    def __init__(self, recent_s: float = 60.0) -> None:
        self._recent_s = recent_s
        self._offsets: deque[tuple[float, float]] = deque()

    def arrived(self, stream_s: float, now: float) -> None:
        """All samples up to ``stream_s`` had arrived at the Unix time ``now``."""
        offset = now - stream_s
        while self._offsets and self._offsets[-1][1] >= offset:
            self._offsets.pop()
        self._offsets.append((stream_s, offset))
        while self._offsets[0][0] < stream_s - self._recent_s:
            self._offsets.popleft()

    def time_of(self, stream_s: float) -> float:
        """The Unix time at which this moment of the stream was received."""
        if not self._offsets:
            raise ValueError("nothing has arrived yet")
        return self._offsets[0][1] + stream_s
