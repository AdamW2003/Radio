"""SSTV in the server: live decoding, decoding of recorded files, and the gallery.

Live decoding is one more consumer of the engine's blocks, with its own thread, FM demodulator and
queue. Listening, squelch and tuning don't affect it. Files are decoded by another thread, as
fast as the computer can without disturbing reception.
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
from typing import Any, Protocol

import numpy as np

from radiokit.decoders.base import Detection
from radiokit.decoders.sstv import SstvDecoder
from radiokit.server.config import SstvSettings
from radiokit.server.gallery import Gallery
from radiokit.server.protocol import encode_sstv_lines
from radiokit.server.receiver import channel_fits
from radiokit.server.recordings import RecordingLibrary, receiver_from_recording
from radiokit.server.workers import BlockWorker, IqBlock
from radiokit.sources.file import FileSource
from radiokit.sources.wav import WavReader
from radiokit.sstv.modes import MODES
from radiokit.sstv.picture import png_bytes
from radiokit.sstv.receiver import SstvImage

__all__ = ["SstvError", "SstvListener", "SstvService", "StreamOrigin", "mode_choices"]

log = logging.getLogger(__name__)

_BANDWIDTH_HZ = 20e3
#: Blocks waiting (~3.5 s) before some are skipped; a skipped block costs a few picture lines.
_QUEUE = 256
#: Longer gaps than this end a picture instead of being bridged.
_MAX_GAP_S = 3.0
_FILE_STEP_S = 0.05


class SstvError(Exception):
    """A request that can't be carried out; the message is for the user."""


class SstvListener(Protocol):
    """Receives what browsers need to know. Called from several threads."""

    def on_sstv(self, state: dict[str, Any]) -> None: ...

    def on_sstv_lines(self, frame: bytes) -> None: ...


@dataclass(frozen=True)
class StreamOrigin:
    """Where a stream comes from, for the time and source stored with pictures.

    ``started`` is the time at which sample ``index`` was received, or ``None`` for live signals.
    """

    source: str
    index: int = 0
    started: dt.datetime | None = None


class SstvService:
    """Owns the SSTV decoder and everything shown about it."""

    def __init__(self, listener: SstvListener, library: RecordingLibrary, gallery: Gallery) -> None:
        self.gallery = gallery
        self._listener = listener
        self._library = library
        self._lock = threading.Lock()  # guards everything up to the next comment
        self._settings = SstvSettings()
        self._shift_hz = 0.0
        self._origin = StreamOrigin("")
        self._live: SstvImage | None = None
        self._last: str | None = None
        self._notice: str | None = None
        self._revision = 0
        self._job: dict[str, Any] | None = None

        # The live decoder; only touched by the worker's thread.
        self._worker = BlockWorker("sstv", self._decode, _QUEUE)
        self._decoder: SstvDecoder | None = None
        self._active: tuple[float, str, float] | None = None  # sample rate, mode, freq
        self._number = 0  # of the live picture, counted across decoders
        self._offset = 0.0
        self._expected = 0
        self._fed = 0  # samples given to the decoder
        self._first_index = 0

        self._job_thread: threading.Thread | None = None
        self._cancel = threading.Event()

    # -- any thread ------------------------------------------------------------------------------
    def launch(self) -> None:
        """Start the decoding thread."""
        self._worker.start()
        self._publish()

    def close(self) -> None:
        """Save a picture in progress and end all threads."""
        self._cancel.set()
        self._worker.call(self._end)
        self._worker.stop(timeout=10)
        if self._job_thread is not None:
            self._job_thread.join(10)

    @property
    def settings(self) -> SstvSettings:
        """Settings in force."""
        with self._lock:
            return self._settings

    def configure(self, settings: SstvSettings) -> None:
        """Switch decoding on or off, or change what is decoded."""
        with self._lock:
            old, self._settings = self._settings, settings
            self._notice = None
        if old.on and not settings.on:
            self._worker.call(self._end)
        self._publish()

    def set_shift(self, shift_hz: float) -> None:
        """Expect the signal this far from its nominal frequency (Doppler shift)."""
        with self._lock:
            self._shift_hz = shift_hz

    def begin(self, origin: StreamOrigin) -> None:
        """A new stream follows (called by the engine before its first block)."""

        def change() -> None:
            self._end()
            with self._lock:
                self._origin = origin

        self._worker.call(change)

    def offer(self, block: IqBlock) -> None:
        """Queue a block if decoding is on. Never blocks."""
        if self._settings.on:
            self._worker.offer(block)

    def end(self) -> None:
        """The stream has ended: keep what was received of a picture."""
        self._worker.call(self._end)

    def deleted(self, picture_id: str) -> None:
        """Tell browsers that a picture is gone."""
        with self._lock:
            self._revision += 1
            if self._last == picture_id:
                self._last = None
        self._publish()

    def live_png(self) -> bytes | None:
        """The picture being received so far."""
        with self._lock:
            image = self._live
        return None if image is None else png_bytes(np.array(image.rgb))

    # -- live decoding (worker thread) -----------------------------------------------------------
    def _decode(self, block: IqBlock) -> None:
        with self._lock:
            settings, shift = self._settings, self._shift_hz
        if not settings.on:
            return
        key = (block.sample_rate, settings.mode, settings.freq)
        gap = block.sample_index - self._expected
        if self._decoder is None or key != self._active or gap > _MAX_GAP_S * block.sample_rate:
            self._end()
            self._start(block, settings, key)
            gap = 0
        decoder = self._decoder
        assert decoder is not None
        if gap > 0:  # keep time, so that the lines after the gap are in the right place
            self._feed(decoder, np.zeros(gap, np.complex64))
        self._expected = block.end_index
        offset = settings.freq + shift - block.center_freq
        if not channel_fits(
            settings.freq + shift, _BANDWIDTH_HZ, block.center_freq, block.sample_rate
        ):
            self._feed(decoder, np.zeros(block.samples.size, np.complex64))
            return
        if offset != self._offset:
            decoder.retune(offset)
            self._offset = offset
        self._feed(decoder, block.samples)

    def _start(self, block: IqBlock, settings: SstvSettings, key: tuple[float, str, float]) -> None:
        self._offset = 0.0
        decoder = SstvDecoder(block.sample_rate, mode=settings.mode)
        decoder.on_start = self._started
        decoder.on_lines = self._lines
        decoder.on_finish = self._finished
        decoder.on_discard = lambda _: self._set_live(None)
        self._decoder, self._active = decoder, key
        self._fed, self._first_index = 0, block.sample_index

    def _feed(self, decoder: SstvDecoder, samples: Any) -> None:
        self._fed += samples.size
        self._report(decoder.process(samples))

    def _report(self, found: list[Detection]) -> None:
        for d in found:
            if d.fields.get("supported") is False:
                with self._lock:
                    self._notice = (
                        f"A picture in an unsupported mode was sent (VIS code {d.fields['vis']})."
                    )
                self._publish()

    def _end(self) -> None:
        decoder = self._decoder
        if decoder is not None:
            decoder.flush()
            self._decoder = self._active = None
        self._set_live(None)

    def _set_live(self, image: SstvImage | None) -> None:
        with self._lock:
            changed, self._live = self._live is not image, image
        if changed:
            self._publish()

    def _started(self, image: SstvImage) -> None:
        with self._lock:
            self._notice = None
            self._number += 1
        self._set_live(image)

    def _lines(self, image: SstvImage, first: int, count: int) -> None:
        self._listener.on_sstv_lines(encode_sstv_lines(image.rgb, self._number, first, count))
        self._publish()

    def _finished(self, image: SstvImage) -> None:
        assert self._active is not None
        rate, _, freq = self._active
        with self._lock:
            origin = self._origin
        if origin.started is None:
            age = self._fed / rate - image.started_s
            when = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=age)
        else:
            into = (self._first_index - origin.index) / rate + image.started_s
            when = origin.started + dt.timedelta(seconds=into)
        self._save(image, when, freq, origin.source)
        self._set_live(None)

    def _save(
        self, image: SstvImage, when: dt.datetime, freq: float | None, source: str
    ) -> str | None:
        try:
            name = self.gallery.save(image, when, freq, source)
        except OSError as exc:
            log.warning("could not save a picture: %s", exc)
            with self._lock:
                self._notice = f"The picture could not be saved: {exc.strerror or exc}"
            self._publish()
            return None
        with self._lock:
            self._last = name
            self._revision += 1
        self._publish()
        return name

    # -- decoding files (own thread) -------------------------------------------------------------
    def decode_file(self, recording_id: str) -> None:
        """Decode a recording from the library in the background.

        Raises:
            SstvError: Unknown or unreadable recording, or another one is being decoded.
        """
        try:
            files = self._library.files(recording_id)
            job = self._open_wav(files["audio"]) if "audio" in files else self._open_iq(files)
        except (OSError, ValueError) as exc:
            raise SstvError(f"This recording can't be decoded: {exc}") from exc
        with self._lock:
            if self._job is not None and self._job["running"]:
                raise SstvError("Another recording is being decoded.")
            self._job = {
                "recording": recording_id,
                "running": True,
                "progress": 0.0,
                "found": 0,
                "problem": None,
                "freq": job.freq,
            }
        started = self._library.started(recording_id)
        self._cancel.clear()
        self._job_thread = threading.Thread(
            target=self._run_job, args=(job, started), name="radiokit-sstv-file", daemon=True
        )
        self._job_thread.start()
        self._publish()

    def cancel_file(self) -> None:
        """Stop decoding a recording; pictures found so far are kept."""
        self._cancel.set()

    def _open_wav(self, path: Path) -> _FileJob:
        reader = WavReader(path)
        decoder = SstvDecoder.for_audio(reader.sample_rate, self.settings.mode)
        size = max(1, round(reader.sample_rate * _FILE_STEP_S * 4))
        return _FileJob(
            path.name,
            decoder,
            map(decoder.process_audio, reader.blocks(size=size)),
            reader.frames / size,
            None,
            reader.close,
        )

    def _open_iq(self, files: dict[str, Path]) -> _FileJob:
        info = self._library.info(files["meta"].name)
        freq = self.settings.freq
        if not channel_fits(freq, _BANDWIDTH_HZ, info.center_freq, info.sample_rate):
            freq = receiver_from_recording(info).freq
        source = FileSource(files["meta"])
        decoder = SstvDecoder(
            info.sample_rate, self.settings.mode, offset_hz=freq - info.center_freq
        )
        size = max(1, round(info.sample_rate * _FILE_STEP_S))
        return _FileJob(
            files["meta"].name,
            decoder,
            map(decoder.process, source.stream(size)),
            math.ceil(info.num_samples / size),
            freq,
            source.close,
        )

    def _run_job(self, job: _FileJob, started: dt.datetime) -> None:
        def save(image: SstvImage) -> None:
            when = started + dt.timedelta(seconds=image.started_s)
            if self._save(image, when, job.freq, job.name):
                self._update_job(found=self._job["found"] + 1 if self._job else 1)

        job.decoder.on_finish = save
        problem = None
        try:
            t0 = time.monotonic()
            for i, _ in enumerate(job.steps):
                if self._cancel.is_set():
                    break
                now = time.monotonic()
                if now - t0 > 0.25:
                    t0 = now
                    self._update_job(progress=min(1.0, i / job.count))
                time.sleep(0.001)  # let the threads that serve the radio go first
            job.decoder.flush()
        except Exception as exc:
            log.warning("decoding %s failed: %s", job.name, exc)
            problem = str(exc)
        finally:
            job.close()
        self._update_job(running=False, progress=1.0, problem=problem)

    def _update_job(self, **changes: Any) -> None:
        with self._lock:
            if self._job is not None:
                self._job = {**self._job, **changes}
        self._publish()

    # -- output ----------------------------------------------------------------------------------
    def _publish(self) -> None:
        with self._lock:
            live = self._live
            state = {
                "type": "sstv",
                **self._settings.model_dump(),
                "shift_hz": self._shift_hz,
                "image": (
                    {
                        "id": self._number,
                        "mode": live.mode.label,
                        "width": live.mode.width,
                        "height": live.mode.height,
                        "lines": live.lines,
                        "from_vis": live.from_vis,
                    }
                    if live
                    else None
                ),
                "last": self._last,
                "notice": self._notice,
                "gallery_rev": self._revision,
                "job": self._job,
            }
            self._listener.on_sstv(state)


@dataclass
class _FileJob:
    """A file being decoded: ``steps`` does the work, ``count`` steps in total."""

    name: str
    decoder: SstvDecoder
    steps: Iterator[Any]
    count: float
    freq: float | None
    close: Callable[[], None]


def mode_choices() -> list[dict[str, str]]:
    """Modes to offer, for the browser."""
    return [{"name": "auto", "label": "Automatic"}] + [
        {"name": m.name, "label": m.label} for m in MODES.values()
    ]
