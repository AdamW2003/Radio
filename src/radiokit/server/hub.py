"""Hand engine output to browsers without ever waiting for one.

Engine threads call :class:`Hub`; it puts each message in every client's bounded
:class:`ClientChannel` and wakes that client's sender task on the event loop.

**Slow browsers.** Dropping at the server's queue isn't enough: megabytes of old rows could
still sit in the TCP buffers and in the browser, and the display would lag further and further
behind. So browsers acknowledge rows, and at most :data:`ROW_WINDOW` unacknowledged rows are in
flight. Beyond that, rows wait in the channel, where the oldest are discarded. A browser that
falls behind therefore loses old rows but always catches up to the present.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
from collections import deque
from typing import Any

__all__ = ["ROW_WINDOW", "ClientChannel", "Hub"]

#: Unacknowledged rows allowed in flight (1 s at the default speed).
ROW_WINDOW = 32
#: Rows waiting per client; older ones are discarded.
_ROW_QUEUE = 32


class ClientChannel:
    """Outgoing messages for one browser. Filled from any thread, drained on ``loop``."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.skipped_rows = 0
        self._loop = loop
        self._lock = threading.Lock()
        self._ready = asyncio.Event()
        self._wake_scheduled = False
        self._rows: deque[tuple[int, bytes]] = deque()
        self._in_flight: deque[int] = deque()
        self._latest: dict[str, str] = {}  # newest message of each type; older are obsolete

    def _wake(self) -> None:  # call with the lock held
        if self._wake_scheduled:
            return
        self._wake_scheduled = True
        with contextlib.suppress(RuntimeError):  # loop already closed: the client is gone
            self._loop.call_soon_threadsafe(self._ready.set)

    def put_row(self, seq: int, frame: bytes) -> None:
        """Queue a waterfall row, discarding the oldest if the client is behind."""
        with self._lock:
            if len(self._rows) >= _ROW_QUEUE:
                self._rows.popleft()
                self.skipped_rows += 1
            self._rows.append((seq, frame))
            if len(self._in_flight) < ROW_WINDOW:
                self._wake()

    def put_json(self, kind: str, text: str) -> None:
        """Queue a status message, replacing an unsent one of the same kind."""
        with self._lock:
            self._latest[kind] = text
            self._wake()

    def ack(self, seq: int) -> None:
        """The browser has received all rows up to ``seq``."""
        with self._lock:
            if seq in self._in_flight:
                while self._in_flight.popleft() != seq:
                    pass
            if self._rows:
                self._wake()

    def _take(self) -> list[str | bytes]:
        with self._lock:
            self._ready.clear()
            self._wake_scheduled = False
            out: list[str | bytes] = list(self._latest.values())
            self._latest.clear()
            while self._rows and len(self._in_flight) < ROW_WINDOW:
                seq, frame = self._rows.popleft()
                self._in_flight.append(seq & 0xFFFFFFFF)
                out.append(frame)
            return out

    async def next_messages(self) -> list[str | bytes]:
        """Wait until something can be sent and return it, status messages first."""
        while True:
            await self._ready.wait()
            if out := self._take():
                return out


class Hub:
    """Fans engine output out to all connected browsers (an ``EngineListener``)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: set[ClientChannel] = set()
        self._state: str | None = None

    def connect(self, client: ClientChannel) -> None:
        """Add a client; it immediately gets the current state."""
        with self._lock:
            self._clients.add(client)
            if self._state is not None:
                client.put_json("state", self._state)

    def disconnect(self, client: ClientChannel) -> None:
        """Remove a client."""
        with self._lock:
            self._clients.discard(client)

    @property
    def client_count(self) -> int:
        """Number of connected browsers."""
        with self._lock:
            return len(self._clients)

    def on_row(self, seq: int, frame: bytes) -> None:
        with self._lock:
            for c in self._clients:
                c.put_row(seq, frame)

    def on_state(self, state: dict[str, Any]) -> None:
        text = json.dumps(state)
        with self._lock:
            self._state = text
            for c in self._clients:
                c.put_json("state", text)

    def on_stats(self, stats: dict[str, Any]) -> None:
        text = json.dumps(stats)
        with self._lock:
            for c in self._clients:
                c.put_json("stats", text)
