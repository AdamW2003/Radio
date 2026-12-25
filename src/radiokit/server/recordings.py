"""The recordings folder: what is in it, and safe access to its files.

Files are addressed by an id, which is the name of the ``.sigmf-meta`` or ``.wav`` file. An id
from a browser is never made into a path: it is looked up among the files that are really in the
folder, so ``../`` and the like simply don't match anything. Links are not followed.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import math
import os
import re
import shutil
import threading
import wave
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from radiokit.device import TUNER_FREQ_RANGE
from radiokit.dsp.convert import bytes_per_sample
from radiokit.server.receiver import ReceiverSettings, channel_fits
from radiokit.sources.file import (
    SIGMF_DATA_EXT,
    SIGMF_META_EXT,
    RecordingInfo,
    read_recording_info,
)

__all__ = [
    "MIN_FREE_BYTES",
    "PassInfo",
    "RecordingLibrary",
    "receiver_from_recording",
    "regular_files",
]

WAV_EXT = ".wav"
#: Recording doesn't start, and stops, when the disk has less room than this.
MIN_FREE_BYTES = 500_000_000
#: Slower recordings than this don't hold a voice channel.
_MIN_RATE = 8e3
#: The end of names made by radiokit, e.g. ``145.8MHz_nbfm_20260102T030405Z``.
_NAME_TIME = re.compile(r"_(\d{8}T\d{6})Z(?:-\d+)?$")


class PassInfo(BaseModel):
    """What a recording of a satellite pass says about it, and nothing about where that was.

    ``time`` is when the satellite rose, to the minute.
    """

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    satellite: str = Field(pattern=r"^[a-z0-9-]{1,40}$")
    name: str = Field(max_length=60)
    catalog_number: int = Field(gt=0, le=999_999_999)
    downlink: str = Field(max_length=40)
    type: Literal["sstv", "packet", "lrpt"]
    freq: float = Field(gt=0)
    bandwidth_hz: float = Field(gt=0)
    time: dt.datetime

    @classmethod
    def of(cls, info: RecordingInfo) -> PassInfo | None:
        """The pass that was recorded, if it was one."""
        try:
            return cls.model_validate(info.global_meta.get("radiokit:pass"))
        except ValidationError:
            return None


def _stem(name: str) -> str:
    return name.removesuffix(WAV_EXT).removesuffix(SIGMF_META_EXT)


def _started(stem: str, modified: float) -> dt.datetime:
    """The time in a name made by radiokit, or else when the file was last changed."""
    if m := _NAME_TIME.search(stem):
        with contextlib.suppress(ValueError):
            return dt.datetime.strptime(m[1], "%Y%m%dT%H%M%S").replace(tzinfo=dt.UTC)
    return dt.datetime.fromtimestamp(modified, dt.UTC)


def regular_files(folder: Path, extensions: tuple[str, ...]) -> Iterator[os.DirEntry[str]]:
    """The files with these extensions in a folder: no subfolders, no links."""
    try:
        with os.scandir(folder) as entries:
            for e in entries:
                if (
                    e.name.endswith(extensions)
                    and e.name.isprintable()  # not e.g. undecodable bytes
                    and e.is_file(follow_symlinks=False)
                ):
                    yield e
    except FileNotFoundError:
        return


def receiver_from_recording(info: RecordingInfo) -> ReceiverSettings:
    """What to listen to when a recording is opened.

    Our own recordings store the receiver settings they were made with. For others, listen at
    the center in a mode that fits the band.
    """
    rate, center = info.sample_rate, info.center_freq
    saved = info.global_meta.get("radiokit:receiver")
    if saved is not None:
        try:
            receiver = ReceiverSettings.model_validate(saved)
        except ValueError:
            pass
        else:
            if channel_fits(receiver.freq, receiver.bandwidth, center, rate):
                return receiver
    if 87.5e6 <= center <= 108e6 and rate >= 200e3:
        return ReceiverSettings(freq=center, mode="wbfm")
    return ReceiverSettings(freq=center, mode="nbfm", bandwidth_hz=min(12.5e3, rate))


class RecordingLibrary:
    """Lists, opens and deletes recordings in one folder (subfolders are ignored).

    Args:
        folder: Created when something is first recorded.
        min_free_bytes: Disk space that recordings leave free.
    """

    def __init__(self, folder: str | Path, min_free_bytes: int = MIN_FREE_BYTES) -> None:
        self.folder = Path(folder).absolute()
        self.min_free_bytes = min_free_bytes
        self._lock = threading.Lock()
        self._unfinished: set[str] = set()

    # -- making recordings ---------------------------------------------------------------------
    def free_bytes(self) -> int:
        """Free space on the disk that holds the folder (which need not exist yet)."""
        path = self.folder
        while not path.exists() and path != path.parent:
            path = path.parent
        return shutil.disk_usage(path).free

    def reserve(
        self, receiver: ReceiverSettings, kinds: Iterable[str], label: str | None = None
    ) -> dict[str, Path]:
        """Choose names for new files (``kinds``: ``"iq"``, ``"audio"``).

        They begin with ``label``, or else with what is being listened to. They are left out of the
        list until :meth:`release`.
        """
        self.folder.mkdir(parents=True, exist_ok=True)
        ts = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
        base = f"{label or f'{receiver.freq / 1e6:.10g}MHz_{receiver.mode}'}_{ts}"
        extensions = {"iq": SIGMF_META_EXT, "audio": WAV_EXT}
        with self._lock:
            n = 1
            while True:
                stem = base if n == 1 else f"{base}-{n}"
                n += 1
                taken = [stem + e for e in (SIGMF_META_EXT, SIGMF_DATA_EXT, WAV_EXT)]
                if not any(t in self._unfinished or (self.folder / t).exists() for t in taken):
                    break
            paths = {k: self.folder / (stem + extensions[k]) for k in kinds}
            self._unfinished |= {p.name for p in paths.values()}
        return paths

    def release(self, paths: Iterable[Path]) -> None:
        """The files are complete: offer them."""
        with self._lock:
            self._unfinished -= {p.name for p in paths}

    # -- finding recordings --------------------------------------------------------------------
    def _files(self) -> Iterator[os.DirEntry[str]]:
        with self._lock:
            unfinished = set(self._unfinished)
        for e in regular_files(self.folder, (SIGMF_META_EXT, WAV_EXT)):
            if e.name not in unfinished:
                yield e

    def _find(self, recording_id: str) -> Path:
        for e in self._files():
            if e.name == recording_id:
                return Path(e.path)
        raise FileNotFoundError("this recording no longer exists")

    def files(self, recording_id: str) -> dict[str, Path]:
        """The files of a recording by role: ``meta`` and ``data``, or ``audio``.

        Raises:
            FileNotFoundError: Unknown id, or a file still being recorded.
        """
        path = self._find(recording_id)
        if path.name.endswith(WAV_EXT):
            return {"audio": path}
        files = {"meta": path}
        data = path.with_name(path.name.removesuffix(SIGMF_META_EXT) + SIGMF_DATA_EXT)
        if data.is_file() and not data.is_symlink():
            files["data"] = data
        return files

    def info(self, recording_id: str) -> RecordingInfo:
        """Read an IQ recording's metadata and check that it can be played.

        Raises:
            FileNotFoundError: Unknown id or missing samples.
            ValueError: It cannot be played; the message says why.
        """
        files = self.files(recording_id)
        if "audio" in files:
            raise ValueError("this is an audio file, not an IQ recording")
        if "data" not in files:
            raise FileNotFoundError("its .sigmf-data file is missing")
        try:
            info = read_recording_info(files["meta"])
            bytes_per_sample(info.datatype)
            rate, center = float(info.sample_rate), float(info.center_freq)
        except (AttributeError, KeyError, TypeError, RecursionError) as exc:
            raise ValueError("its metadata is damaged") from exc
        if not math.isfinite(rate) or rate < _MIN_RATE:
            raise ValueError("its sample rate is too low")
        if not 0 <= center <= TUNER_FREQ_RANGE[1]:  # also catches NaN
            raise ValueError(f"its frequency is above {TUNER_FREQ_RANGE[1] / 1e6:g} MHz")
        if info.num_samples == 0:
            raise ValueError("it is empty")
        return info

    def started(self, recording_id: str) -> dt.datetime:
        """When the recording was started, as well as can be told."""
        path = self.files(recording_id).get("meta") or self.files(recording_id)["audio"]
        if path.name.endswith(SIGMF_META_EXT):
            with contextlib.suppress(OSError, ValueError, TypeError):
                when = dt.datetime.fromisoformat(self.info(recording_id).datetime or "")
                return when if when.tzinfo else when.replace(tzinfo=dt.UTC)
        return _started(_stem(path.name), path.stat().st_mtime)

    def _describe(self, entry: os.DirEntry[str]) -> dict[str, Any]:
        stat = entry.stat(follow_symlinks=False)
        audio = entry.name.endswith(WAV_EXT)
        name = _stem(entry.name)
        started = _started(name, stat.st_mtime)
        out: dict[str, Any] = {
            "id": entry.name,
            "name": name,
            "kind": "audio" if audio else "iq",
            "started": started.isoformat(),
            "bytes": stat.st_size,
            "seconds": None,
            "center_freq": None,
            "sample_rate": None,
            "problem": None,
            "pass": None,
        }
        try:
            if audio:
                with wave.open(entry.path, "rb") as w:
                    out["seconds"] = w.getnframes() / w.getframerate()
            else:
                data = self.files(entry.name).get("data")
                out["bytes"] += data.stat().st_size if data else 0
                info = self.info(entry.name)
                out |= {
                    "seconds": info.duration_s,
                    "center_freq": info.center_freq,
                    "sample_rate": info.sample_rate,
                }
                received = PassInfo.of(info)
                out["pass"] = received.model_dump(mode="json") if received else None
        except wave.Error:
            pass  # e.g. floating point: we can't tell its length, but a browser can play it
        except (OSError, EOFError, ValueError, ZeroDivisionError) as exc:
            out["problem"] = str(exc) or "it is damaged"
        return out

    def list(self) -> list[dict[str, Any]]:
        """Describe every finished recording, newest first."""
        found = []
        for e in self._files():
            try:
                found.append(self._describe(e))
            except FileNotFoundError:
                continue  # deleted just now
        return sorted(found, key=lambda r: (r["started"], r["id"]), reverse=True)

    def delete(self, recording_id: str) -> None:
        """Delete a recording's files for good.

        Raises:
            FileNotFoundError: Unknown id, or a file still being recorded.
        """
        # Samples first: if that fails, the recording stays in the list and can be retried.
        files = self.files(recording_id)
        for role in ("data", "meta", "audio"):
            if role in files:
                files[role].unlink(missing_ok=True)
