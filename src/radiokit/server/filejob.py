"""Decoding a recording in the background, for SSTV and packet radio.

One recording at a time, on a thread of its own, as fast as the computer can without disturbing
reception.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from radiokit.decoders.base import Decoder, Detection
from radiokit.server.recordings import RecordingLibrary
from radiokit.sources.file import FileSource, RecordingInfo
from radiokit.sources.wav import WavReader

__all__ = ["FileJob", "FileJobs", "JobError"]

log = logging.getLogger(__name__)

_STEP_S = 0.05


class JobError(Exception):
    """A request that can't be carried out; the message is for the user."""


@dataclass
class FileJob:
    """A file to be decoded.

    Attributes:
        name: Of the file.
        decoder: What decodes it.
        steps: Each step decodes a piece and returns what was found in it.
        count: How many steps there are.
        freq: What is decoded, or ``None`` if that isn't known, because the file has audio.
        started: When it was recorded, as well as can be told.
        close: Closes the file.
    """

    name: str
    decoder: Decoder
    steps: Iterator[list[Detection]]
    count: float
    freq: float | None
    started: dt.datetime
    close: Callable[[], None]

    @classmethod
    def open(
        cls,
        library: RecordingLibrary,
        recording_id: str,
        choose_freq: Callable[[RecordingInfo], float],
        for_iq: Callable[[RecordingInfo, float], Decoder],
        for_audio: Callable[[float], Decoder],
    ) -> FileJob:
        """Prepare to decode a recording.

        Args:
            library: Where it is.
            recording_id: Which one.
            choose_freq: What to decode from a recording of IQ.
            for_iq: Makes the decoder for that, given the frequency.
            for_audio: The same for audio, given its sample rate.

        Raises:
            JobError: It is unknown or unreadable.
        """
        try:
            files = library.files(recording_id)
            started = library.started(recording_id)
            if "audio" in files:
                return cls._open_wav(files["audio"], started, for_audio)
            info = library.info(files["meta"].name)
            freq = choose_freq(info)
            decoder = for_iq(info, freq)
            source = FileSource(files["meta"])
        except (OSError, ValueError) as exc:
            raise JobError(f"This recording can't be decoded: {exc}") from exc
        size = max(1, round(info.sample_rate * _STEP_S))
        return cls(
            files["meta"].name,
            decoder,
            map(decoder.process, source.stream(size)),
            math.ceil(info.num_samples / size),
            freq,
            started,
            source.close,
        )

    @classmethod
    def _open_wav(
        cls, path: Path, started: dt.datetime, for_audio: Callable[[float], Decoder]
    ) -> FileJob:
        reader = WavReader(path)
        try:
            decoder = for_audio(reader.sample_rate)
        except ValueError:
            reader.close()
            raise
        size = max(1, round(reader.sample_rate * _STEP_S * 4))
        steps = map(decoder.process_audio, reader.blocks(size=size))
        return cls(path.name, decoder, steps, reader.frames / size, None, started, reader.close)


class FileJobs:
    """Runs jobs, and remembers the latest one for browsers.

    Args:
        name: For the thread.
        changed: Called after every change, from several threads.
    """

    def __init__(self, name: str, changed: Callable[[], None]) -> None:
        self._name = name
        self._changed = changed
        self._lock = threading.Lock()
        self._state: dict[str, Any] | None = None
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()

    @property
    def state(self) -> dict[str, Any] | None:
        """The latest job: ``recording``, ``running``, ``progress``, ``found``, ``problem`` and
        ``freq``."""
        with self._lock:
            return self._state

    @property
    def running(self) -> bool:
        """Whether a recording is being decoded."""
        state = self.state
        return state is not None and bool(state["running"])

    def start(
        self,
        recording_id: str,
        job: FileJob,
        take: Callable[[list[Detection]], None] = lambda found: None,
    ) -> None:
        """Decode ``job`` in the background. ``take`` gets what is found, on that thread.

        Raises:
            JobError: Another one is running.
        """
        with self._lock:
            if self._state is not None and self._state["running"]:
                job.close()
                raise JobError("Another recording is being decoded.")
            self._cancel.clear()  # (not later: from here on, others can cancel this job)
            self._state = {
                "recording": recording_id,
                "running": True,
                "progress": 0.0,
                "found": 0,
                "problem": None,
                "freq": job.freq,
            }
            self._thread = threading.Thread(
                target=self._run, args=(job, take), name=f"radiokit-{self._name}-file", daemon=True
            )
            self._thread.start()
        self._changed()

    def cancel(self) -> None:
        """Stop the job. What was found so far is kept."""
        self._cancel.set()

    def close(self) -> None:
        """Stop the job and wait for its thread."""
        with self._lock:  # a job that is about to start does so first
            self._cancel.set()
            thread = self._thread
        if thread is not None:
            thread.join(10)

    def add_found(self, count: int = 1) -> None:
        """Something was found."""
        state = self.state
        if count and state is not None:
            self._update(found=state["found"] + count)

    def _run(self, job: FileJob, take: Callable[[list[Detection]], None]) -> None:
        problem = None
        try:
            t0 = time.monotonic()
            for i, found in enumerate(job.steps):
                take(found)
                if self._cancel.is_set():
                    break
                now = time.monotonic()
                if now - t0 > 0.25:
                    t0 = now
                    self._update(progress=min(1.0, i / job.count))
                time.sleep(0.001)  # let the threads that serve the radio go first
            take(job.decoder.flush())
        except Exception as exc:
            log.warning("decoding %s failed: %s", job.name, exc)
            problem = str(exc)
        finally:
            job.close()
        self._update(running=False, progress=1.0, problem=problem)

    def _update(self, **changes: Any) -> None:
        with self._lock:
            if self._state is not None:
                self._state = {**self._state, **changes}
        self._changed()
