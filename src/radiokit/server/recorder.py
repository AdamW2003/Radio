"""Write a recording to disk without ever holding up the radio.

Every recording has its own thread. The engine and audio threads only append to bounded queues;
the recording's thread empties them a few times a second. If the disk stalls for longer than
the queue lasts, the oldest samples are lost, and the gap is noted in the file and the UI.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
import threading
from collections import deque
from collections.abc import Callable
from typing import Any

from radiokit.dsp.types import FloatArray
from radiokit.server.receiver import AUDIO_RATE, ReceiverSettings
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.workers import IqBlock
from radiokit.sinks import SigMFRecorder, WavSink
from radiokit.sources.base import SourceInfo

__all__ = ["Recording"]

log = logging.getLogger(__name__)

_WRITE_INTERVAL_S = 0.2
#: How long the disk may stall before IQ samples are lost (~100 MB of memory at 2.4 MS/s).
_IQ_QUEUE_S = 5.0
#: Audio chunks (one per IQ block, ~14 ms) waiting at most: about a minute.
_AUDIO_QUEUE = 4096
#: WAV sizes are 32-bit numbers.
_MAX_WAV_FRAMES = (2**32 - 4096) // 2


class Recording:
    """One press of the record button: an IQ file, an audio file or both.

    Args:
        library: Provides names and the folder.
        info: The source being recorded.
        receiver: What is being listened to; names the files and is stored with the IQ.
        block_s: Length of the IQ blocks that will be offered.
        iq, audio: What to record.
        on_done: Called from the recording's thread when its files are complete.
        label: Begins the names of the files, instead of what is being listened to.
        details: More to store with the IQ.
    """

    def __init__(
        self,
        library: RecordingLibrary,
        info: SourceInfo,
        receiver: ReceiverSettings,
        block_s: float,
        *,
        iq: bool,
        audio: bool,
        on_done: Callable[[Recording], object],
        label: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.iq = iq
        self.audio = audio
        #: Why the recording ended by itself, if it did.
        self.problem: str | None = None
        self._library = library
        self._info = info
        self._receiver = receiver
        self._on_done = on_done
        self._label = label
        self._details = details or {}
        self._best_snr_db: float | None = None
        self._blocks: deque[IqBlock] = deque(maxlen=math.ceil(_IQ_QUEUE_S / block_s))
        self._chunks: deque[FloatArray] = deque(maxlen=_AUDIO_QUEUE)
        self._finish = threading.Event()
        self._sigmf: SigMFRecorder | None = None
        self._wav: WavSink | None = None
        self._expected: int | None = None  # sample index of the next block if nothing is lost
        self._lost = 0
        self._free = 0
        self._thread = threading.Thread(target=self._run, name="radiokit-recorder", daemon=True)

    # -- any thread ----------------------------------------------------------------------------
    def start(self) -> None:
        """Open the files and start writing (in the recording's own thread)."""
        self._thread.start()

    def offer_iq(self, block: IqBlock) -> None:
        """Queue IQ samples. Never blocks."""
        if self.iq and not self._finish.is_set():
            self._blocks.append(block)

    def offer_audio(self, samples: FloatArray) -> None:
        """Queue audio samples. Never blocks."""
        if self.audio and not self._finish.is_set():
            self._chunks.append(samples)

    def note_snr(self, snr_db: float) -> None:
        """Remember the best signal-to-noise ratio, to store it at the end."""
        if self._best_snr_db is None or snr_db > self._best_snr_db:
            self._best_snr_db = snr_db

    def finish(self, problem: str | None = None) -> None:
        """Write what is queued and complete the files, without waiting for it."""
        if problem and not self._finish.is_set():
            self.problem = problem
        self._finish.set()

    def join(self, timeout: float) -> bool:
        """Wait until the files are complete."""
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def status(self) -> dict[str, Any]:
        """Progress to show while recording."""
        iq, wav = self._sigmf, self._wav
        seconds = size = 0.0
        if wav is not None:
            seconds = wav.frames_written / AUDIO_RATE
            size += 2 * wav.frames_written
        if iq is not None:
            seconds = iq.samples_written / iq.sample_rate
            size += iq.bytes_written
        return {
            "seconds": seconds,
            "bytes": int(size),
            "free_bytes": self._free,
            "lost_samples": self._lost,
        }

    # -- recording thread ----------------------------------------------------------------------
    def _run(self) -> None:
        paths = {}
        try:
            kinds = [k for k, on in (("iq", self.iq), ("audio", self.audio)) if on]
            if self._disk_is_full():
                raise OSError("There is not enough free disk space to record.")
            paths = self._library.reserve(self._receiver, kinds, self._label)
            if "audio" in paths:
                self._wav = WavSink(paths["audio"], AUDIO_RATE)
                self._wav.open()
            while not self._finish.wait(_WRITE_INTERVAL_S):
                self._write_queued(paths)
                if self._disk_is_full():
                    self.finish("Recording stopped because the disk is almost full. It was saved.")
                elif self._wav is not None and self._wav.frames_written > _MAX_WAV_FRAMES:
                    self.finish("Recording stopped at the size limit of WAV files. It was saved.")
            self._write_queued(paths)
        except Exception as exc:
            log.warning("recording failed: %s", exc)
            self._fail(exc)
        if self._sigmf is not None and self._best_snr_db is not None:
            self._sigmf.extra["best_snr_db"] = round(self._best_snr_db, 1)
        for sink in (self._sigmf, self._wav):
            try:
                if sink is not None:
                    sink.close()
            except Exception as exc:
                log.warning("could not complete a recording: %s", exc)
                self._fail(exc)
        self._blocks.clear()
        self._chunks.clear()
        self._library.release(paths.values())
        self._on_done(self)

    def _fail(self, exc: Exception) -> None:
        self.problem = f"Recording failed: {getattr(exc, 'strerror', None) or exc}"
        self._finish.set()

    def _disk_is_full(self) -> bool:
        self._free = self._library.free_bytes()
        return self._free < self._library.min_free_bytes

    def _write_queued(self, paths: dict[str, Any]) -> None:
        # Only what is there now, so that a slow disk can't keep us here.
        for _ in range(len(self._blocks)):
            self._write_iq(self._blocks.popleft(), paths)
        if self._wav is not None:
            for _ in range(len(self._chunks)):
                self._wav.write(self._chunks.popleft())

    def _write_iq(self, block: IqBlock, paths: dict[str, Any]) -> None:
        if self._sigmf is None:
            if block.center_freq != self._info.center_freq:
                return  # received before the last retune, still in the dongle's queue then
            started = dt.datetime.now(dt.UTC) - dt.timedelta(
                seconds=(len(self._blocks) + 1) * block.samples.size / block.sample_rate
            )
            sink = SigMFRecorder.from_source_info(
                paths["iq"],
                self._info,
                extra={"receiver": self._receiver.model_dump(), **self._details},
                start_time=started.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
            )
            sink.open()
            self._sigmf = sink
        elif self._expected is not None and block.sample_index > self._expected:
            gap = block.sample_index - self._expected
            self._sigmf.on_dropped(self._sigmf.samples_written, gap)
            self._lost += gap
        self._sigmf.write(block.samples)
        if self._expected is None:
            self._sigmf.checkpoint()  # from here on, even a power failure leaves a usable file
        self._expected = block.end_index
