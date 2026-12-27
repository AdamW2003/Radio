"""Hand engine output to browsers without ever waiting for one.

Engine threads call :class:`Hub`; it puts each message in every client's bounded
:class:`ClientChannel` and wakes that client's sender task on the event loop.

**Slow browsers.** Dropping at the server's queue isn't enough: megabytes of old rows could
still sit in the TCP buffers and in the browser, and the display would lag further and further
behind. So browsers acknowledge rows, and at most :data:`ROW_WINDOW` unacknowledged rows are in
flight. Beyond that, rows wait in the channel, where the oldest are discarded. A browser that
falls behind therefore loses old rows but always catches up to the present.

**Audio** goes out before rows, and rows go out a few at a time, so a burst of rows cannot delay
it. Audio is only discarded if a browser takes none for :data:`AUDIO_QUEUE_S` seconds.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
from collections import deque
from typing import Any

__all__ = ["AUDIO_QUEUE_S", "ROW_WINDOW", "ClientChannel", "Hub"]

#: Unacknowledged rows allowed in flight (1 s at the default speed).
ROW_WINDOW = 32
#: Rows waiting per client; older ones are discarded.
_ROW_QUEUE = 32
#: Rows sent before looking for new audio again.
_ROW_BATCH = 4
#: Unsent answers after which a client's commands are no longer read.
_MAX_REPLIES = 64
#: Pieces of an SSTV picture, or rows of the spectrum of echoes, waiting per client (over a minute's
#: worth), and sent at once.
_PICTURE_QUEUE = 256
_PICTURE_BATCH = 16
#: Audio waiting per client, in seconds; older audio is discarded.
AUDIO_QUEUE_S = 1.0


class ClientChannel:
    """Outgoing messages for one browser. Filled from any thread, drained on ``loop``."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.skipped_rows = 0
        self.skipped_audio = 0
        self._loop = loop
        self._lock = threading.Lock()
        self._ready = asyncio.Event()
        self._wake_scheduled = False
        self._rows: deque[tuple[int, bytes]] = deque()
        self._in_flight: deque[int] = deque()
        self._listening = False
        self._audio: deque[tuple[float, bytes]] = deque()  # (seconds, frame)
        self._audio_s = 0.0
        self._latest: dict[str, str] = {}  # newest message of each type; older are obsolete
        self._replies: deque[str] = deque()
        self._picture: deque[bytes] = deque(maxlen=_PICTURE_QUEUE)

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

    def listen(self, on: bool) -> None:
        """Start or stop queueing audio for this client."""
        with self._lock:
            self._listening = on
            self._audio.clear()
            self._audio_s = 0.0

    def put_audio(self, seconds: float, frame: bytes) -> None:
        """Queue audio if the client is listening."""
        with self._lock:
            if not self._listening:
                return
            self._audio.append((seconds, frame))
            self._audio_s += seconds
            while self._audio_s > AUDIO_QUEUE_S and len(self._audio) > 1:
                self._audio_s -= self._audio.popleft()[0]
                self.skipped_audio += 1
            self._wake()

    def put_json(self, kind: str, text: str) -> None:
        """Queue a status message, replacing an unsent one of the same kind."""
        with self._lock:
            self._latest[kind] = text
            self._wake()

    def put_picture(self, frame: bytes) -> None:
        """Queue some lines of an SSTV picture, or a row of the spectrum of echoes."""
        with self._lock:
            self._picture.append(frame)
            self._wake()

    async def put_reply(self, text: str) -> None:
        """Queue the answer to a command (on the event loop).

        It is sent after any state change the command caused. A client that sends commands
        without reading the answers is made to wait.
        """
        while len(self._replies) >= _MAX_REPLIES:
            await asyncio.sleep(0.05)
        with self._lock:
            self._replies.append(text)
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
            out += self._replies
            self._replies.clear()
            out += [frame for _, frame in self._audio]
            self._audio.clear()
            self._audio_s = 0.0
            for _ in range(min(_PICTURE_BATCH, len(self._picture))):
                out.append(self._picture.popleft())
            if self._picture:
                self._ready.set()
            for _ in range(_ROW_BATCH):
                if not self._rows or len(self._in_flight) >= ROW_WINDOW:
                    break
                seq, frame = self._rows.popleft()
                self._in_flight.append(seq & 0xFFFFFFFF)
                out.append(frame)
            else:
                if self._rows:
                    self._ready.set()  # more to send, after whatever audio arrives meanwhile
            return out

    async def next_messages(self) -> list[str | bytes]:
        """Wait until something can be sent and return it, status and audio first."""
        while True:
            await self._ready.wait()
            if out := self._take():
                return out


class Hub:
    """Fans engine output out to all connected browsers (an ``EngineListener``)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: set[ClientChannel] = set()
        self._current: dict[str, str] = {}  # what a new client has to know

    def connect(self, client: ClientChannel) -> None:
        """Add a client; it immediately gets the current state."""
        with self._lock:
            self._clients.add(client)
            for kind, text in self._current.items():
                client.put_json(kind, text)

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

    def on_audio(self, seconds: float, frame: bytes) -> None:
        with self._lock:
            for c in self._clients:
                c.put_audio(seconds, frame)

    def on_meter(self, meter: dict[str, Any]) -> None:
        text = json.dumps(meter)
        with self._lock:
            for c in self._clients:
                c.put_json("meter", text)

    def on_state(self, state: dict[str, Any]) -> None:
        self._announce("state", state)

    def on_passes(self, state: dict[str, Any]) -> None:
        self._announce("passes", state)

    def on_satellites(self, state: dict[str, Any]) -> None:
        self._announce("satellites", state)

    def on_aircraft(self, state: dict[str, Any]) -> None:
        self._announce("aircraft", state)

    def on_ships(self, state: dict[str, Any]) -> None:
        self._announce("ships", state)

    def on_balloons(self, state: dict[str, Any]) -> None:
        self._announce("balloons", state)

    def on_sensors(self, state: dict[str, Any]) -> None:
        self._announce("sensors", state)

    def on_meteor(self, state: dict[str, Any]) -> None:
        self._announce("meteor", state)

    def on_packets(self, state: dict[str, Any]) -> None:
        self._announce("packets", state)

    def on_rds(self, state: dict[str, Any]) -> None:
        self._announce("rds", state)

    def on_scan(self, state: dict[str, Any]) -> None:
        self._announce("scan", state)

    def on_echoes(self, state: dict[str, Any]) -> None:
        self._announce("echoes", state)

    def on_echo_row(self, frame: bytes) -> None:
        self._show(frame)

    def on_sstv(self, state: dict[str, Any]) -> None:
        self._announce("sstv", state)

    def on_sstv_lines(self, frame: bytes) -> None:
        self._show(frame)

    def _show(self, frame: bytes) -> None:
        with self._lock:
            for c in self._clients:
                c.put_picture(frame)

    def _announce(self, kind: str, message: dict[str, Any]) -> None:
        """Send a message to all clients now, and to later ones when they connect."""
        text = json.dumps(message)
        with self._lock:
            self._current[kind] = text
            for c in self._clients:
                c.put_json(kind, text)

    def on_stats(self, stats: dict[str, Any]) -> None:
        text = json.dumps(stats)
        with self._lock:
            for c in self._clients:
                c.put_json("stats", text)
