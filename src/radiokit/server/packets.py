"""Packet radio in the server: who is heard through the space station, and where they say they are.

Packets are read live while a pass on a packet downlink has the radio, and from recordings, as
fast as the computer can. Both replace what was read before: it is a view of one pass, not a log.
The pass is recorded anyway, so it can always be read again.

All of it is what somebody sent, under any name they liked.
"""

from __future__ import annotations

import datetime as dt
import itertools
import threading
from collections import OrderedDict, deque
from collections.abc import Callable
from typing import Any, Protocol

from radiokit.config.satellites import Downlink, load_satellites
from radiokit.decoders.base import Detection
from radiokit.decoders.packet import PacketDecoder
from radiokit.packet.demod import CHANNEL_HZ
from radiokit.server.config import Location
from radiokit.server.filejob import FileJob, FileJobs, JobError
from radiokit.server.receiver import channel_fits
from radiokit.server.recordings import PassInfo, RecordingLibrary, receiver_from_recording
from radiokit.server.sstv import StreamOrigin
from radiokit.server.tracking import from_here
from radiokit.server.workers import BlockWorker, IqBlock
from radiokit.sources.file import RecordingInfo

__all__ = ["PacketListener", "PacketService"]

#: Blocks waiting (~3.5 s) before some are skipped; a skipped block costs the packet in it.
_QUEUE = 256
_PUBLISH_INTERVAL_S = 0.5
#: Doppler shift of a low satellite, as a part of the frequency, and what a dongle can be off.
_MAX_DOPPLER = 2.5e-5
_MAX_ERROR = 2e-6
#: At most so many are shown. The oldest go first.
_MAX_PACKETS = 60
_MAX_STATIONS = 200


class PacketListener(Protocol):
    """Receives what browsers need to know. Called from the service's own threads."""

    def on_packets(self, state: dict[str, Any]) -> None: ...


def _search_hz(freq: float) -> float:
    return freq * (_MAX_DOPPLER + _MAX_ERROR)


def _fits(freq: float, center: float, sample_rate: float) -> bool:
    return channel_fits(freq, 2 * (_search_hz(freq) + CHANNEL_HZ), center, sample_rate)


class PacketService:
    """Owns the packet decoder and what was heard.

    Args:
        listener: Where the picture goes, at most twice a second.
        library: The recordings.
        location: Where the antenna is, if known. Only used for distances.
    """

    def __init__(
        self,
        listener: PacketListener,
        library: RecordingLibrary,
        location: Callable[[], Location | None] = lambda: None,
    ) -> None:
        self.location = location
        self._listener = listener
        self._library = library
        self._lock = threading.Lock()  # guards everything up to the next comment
        self._freq: float | None = None  # what to read live, or nothing
        self._origin = StreamOrigin("")
        self._from: dict[str, Any] | None = None  # what the lists are from
        self._count = 0
        self._packets: deque[dict[str, Any]] = deque(maxlen=_MAX_PACKETS)
        self._stations: OrderedDict[tuple[str, str | None], dict[str, Any]] = OrderedDict()
        self._ids = itertools.count(1)

        # The live decoder; only touched by the worker's thread.
        self._worker = BlockWorker("packets", self._decode, _QUEUE)
        self._decoder: PacketDecoder | None = None
        self._active: tuple[float, float, float] | None = None  # sample rate, center, frequency
        self._expected = 0
        self._fed = 0  # samples given to the decoder, and lost ones

        self._jobs = FileJobs("packets", lambda: self._dirty.set())
        self._dirty = threading.Event()
        self._closed = threading.Event()
        self._publisher = threading.Thread(
            target=self._run_publisher, name="radiokit-packets-list", daemon=True
        )

    # -- any thread ------------------------------------------------------------------------------
    def launch(self) -> None:
        """Start the threads."""
        self._worker.start()
        self._publisher.start()

    def close(self) -> None:
        """End all threads."""
        self._jobs.cancel()
        self._worker.stop(timeout=10)
        self._jobs.close()
        self._closed.set()
        self._dirty.set()
        if self._publisher.is_alive():
            self._publisher.join(5)

    def listen(self, freq: float | None) -> None:
        """Read what is sent on ``freq`` whenever the radio receives it, or stop."""
        with self._lock:
            before, self._freq = self._freq, freq
        if freq is None:
            if before is not None:
                self._worker.call(self._end)
        else:
            self._jobs.close()  # the radio goes first; the recording is still there
            self._clear(None, freq, dt.datetime.now(dt.UTC))
        self._dirty.set()

    def begin(self, origin: StreamOrigin) -> None:
        """A new stream follows (called by the engine before its first block)."""

        def change() -> None:
            self._end()
            with self._lock:
                self._origin = origin

        self._worker.call(change)

    def offer(self, block: IqBlock) -> None:
        """Queue a block if packets are to be read from it. Never blocks."""
        freq = self._freq
        if freq is not None and _fits(freq, block.center_freq, block.sample_rate):
            self._worker.offer(block)

    def end(self) -> None:
        """The stream has ended."""
        self._worker.call(self._end)

    # -- live decoding (worker thread) -----------------------------------------------------------
    def _decode(self, block: IqBlock) -> None:
        freq = self._freq
        if freq is None:
            return
        key = (block.sample_rate, block.center_freq, freq)
        if key != self._active or self._decoder is None or block.sample_index < self._expected:
            self._end()
            self._decoder = PacketDecoder(
                block.sample_rate, freq - block.center_freq, _search_hz(freq)
            )
            self._active, self._fed = key, 0
            with self._lock:
                if self._from is not None:
                    self._from = {**self._from, "simulated": self._origin.source == "simulated"}
        elif block.sample_index > self._expected:
            self._decoder.skip(block.sample_index - self._expected)
            self._fed += block.sample_index - self._expected
        self._expected = block.end_index
        self._fed += block.samples.size
        self._take_live(self._decoder.process(block.samples))

    def _end(self) -> None:
        if self._decoder is not None:
            self._take_live(self._decoder.flush())
        self._decoder = self._active = None

    def _take_live(self, found: list[Detection]) -> None:
        if found and self._active is not None:
            started = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=self._fed / self._active[0])
            self._add(found, started)

    # -- recordings (own thread) -----------------------------------------------------------------
    def decode_file(self, recording_id: str) -> None:
        """Read the packets in a recording, in the background.

        Raises:
            JobError: Unknown or unreadable recording, or the service is busy.
        """
        if self._freq is not None:
            raise JobError("Packets are being received. Try again when the pass is over.")
        job = FileJob.open(
            self._library,
            recording_id,
            self._choose_freq,
            lambda info, freq: PacketDecoder(
                info.sample_rate,
                freq - info.center_freq,
                min(
                    _search_hz(freq),
                    info.sample_rate / 2 - CHANNEL_HZ - abs(freq - info.center_freq),
                ),
            ),
            PacketDecoder.for_audio,
        )
        started = self._library.started(recording_id)
        cleared = False

        def take(found: list[Detection]) -> None:
            nonlocal cleared
            if not cleared:  # (not earlier: the job may be refused)
                cleared = True
                self._clear(recording_id, job.freq, started)
            if found:
                self._add(found, started)
                self._jobs.add_found(len(found))

        self._jobs.start(recording_id, job, take)

    def cancel_file(self) -> None:
        """Stop reading a recording. What was found is kept."""
        self._jobs.cancel()

    @staticmethod
    def _choose_freq(info: RecordingInfo) -> float:
        """The downlink that was recorded, or one that is in the band, or what was listened to."""
        received = PassInfo.of(info)
        links: list[Downlink] = [
            d for s in load_satellites().values() for d in s.downlinks if d.type == "packet"
        ]
        wanted = [received.freq] if received and received.type == "packet" else []
        for freq in [*wanted, *(d.freq for d in links)]:
            if channel_fits(freq, 2 * CHANNEL_HZ, info.center_freq, info.sample_rate):
                return freq
        return receiver_from_recording(info).freq

    # -- what was heard --------------------------------------------------------------------------
    def _clear(self, recording: str | None, freq: float | None, started: dt.datetime) -> None:
        with self._lock:
            self._from = {
                "recording": recording,
                "simulated": False,
                "freq": freq,
                "started": _stamp(started),
            }
            self._count = 0
            self._packets.clear()
            self._stations.clear()

    def _add(self, found: list[Detection], started: dt.datetime) -> None:
        with self._lock:
            for d in found:
                f = d.fields
                when = _stamp(started + dt.timedelta(seconds=d.time_s))
                self._count += 1
                self._packets.append(
                    {
                        "id": self._count,
                        "time": when,
                        "source": f["source"],
                        "destination": f["destination"],
                        "path": f["path"],
                        "report": f["report"],
                        "name": f["name"],
                        "to": f["to"],
                        # What can't be understood is shown as it is.
                        "text": f["text"],
                        "signal_db": f["signal_db"],
                        "offset_hz": f["offset_hz"],
                    }
                )
                self._update(f["source"], None, when, f)
                if f["name"] is not None:
                    self._update(f["name"], f["source"], when, f)
        self._dirty.set()

    def _update(self, name: str, reporter: str | None, when: str, f: dict[str, Any]) -> None:
        """Remember a sender, or an object that somebody reports on. With the lock held."""
        key = (name, reporter)
        entry = self._stations.pop(key, None) or {
            # Not the name, which can contain anything. Never used again.
            "id": f"heard-{next(self._ids)}",
            "name": name,
            "reporter": reporter,
            "packets": 0,
            **dict.fromkeys(_ABOUT),
        }
        entry |= {"time": when, "packets": entry["packets"] + 1, "relayed_by": f["repeaters"]}
        if f["gone"] and reporter:
            return
        about_itself = f["report"] == "position" or reporter is not None
        if about_itself:
            entry |= {k: f[k] for k in _ABOUT}
        self._stations[key] = entry
        if len(self._stations) > _MAX_STATIONS:
            self._stations.popitem(last=False)

    # -- output (publisher thread) ---------------------------------------------------------------
    def _run_publisher(self) -> None:
        published: dict[str, Any] | None = None
        while not self._closed.is_set():
            self._dirty.clear()
            state = self.state()
            if state != published:
                published = state
                self._listener.on_packets(state)
                self._closed.wait(_PUBLISH_INTERVAL_S)
            self._dirty.wait()

    def state(self) -> dict[str, Any]:
        """The message for browsers."""
        place = self.location()
        with self._lock:
            stations = []
            for entry in reversed(self._stations.values()):
                position = None
                if entry["latitude"] is not None:
                    position = (entry["latitude"], entry["longitude"])
                distance, bearing = from_here(place, position)
                stations.append({**entry, "distance_km": distance, "bearing_deg": bearing})
            return {
                "type": "packets",
                "receiving": self._freq,
                "from": self._from,
                "count": self._count,
                "packets": list(reversed(self._packets)),
                "stations": stations,
                "job": self._jobs.state,
            }


#: What a report with a position says about whom it is about.
_ABOUT = (
    "latitude", "longitude", "within_km", "symbol", "course", "speed_kn", "altitude_m", "text",
)  # fmt: skip


def _stamp(when: dt.datetime) -> str:
    return when.astimezone(dt.UTC).isoformat(timespec="seconds")
