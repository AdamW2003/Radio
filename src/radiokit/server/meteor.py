"""Images of the Meteor-M weather satellites: made from recordings by SatDump, kept in a gallery.

A recording is decoded in the background, by a separate program with the lowest priority, so that
the radio is not disturbed. That a recording has no image in it is a normal result, not an error.

Each pass has a folder of its own in the gallery, named like its recording, so decoding the same one
again replaces the images. As with recordings, the names a browser sends are only looked up, never
made into paths.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import logging
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from radiokit.server import satdump
from radiokit.server.orbit import Orbit
from radiokit.server.receiver import channel_fits
from radiokit.server.recordings import (
    PassInfo,
    RecordingLibrary,
    receiver_from_recording,
    regular_files,
)
from radiokit.server.satdump import LINES_PER_STRIP, RawImage, Results, SatDumpError, Step
from radiokit.server.swath import (
    WIDTH,
    Comparison,
    Geometry,
    Swath,
    SwathError,
    compare_with_coast,
    read_coast,
)
from radiokit.sources.file import RecordingInfo

__all__ = ["MeteorError", "MeteorGallery", "MeteorListener", "MeteorPass", "MeteorService"]

log = logging.getLogger(__name__)

#: Where Meteor-M satellites send images, and how wide the signal is with its Doppler shift.
FREQUENCIES = (137.9e6, 137.1e6)
_BANDWIDTH_HZ = 150e3
#: Each of the two attempts may take this long. A pass of 15 minutes normally takes one or two.
_LIMIT_S = 30 * 60.0
_INFO = "pass.json"
_PREVIEW = "preview.jpg"
_PREVIEW_WIDTH = 480
_WORK = ".work-"
#: The names by which the satellites call themselves in SatDump's results.
_SATELLITES = {
    "METEOR-M2-3": ("meteor-m2-3", "Meteor-M N2-3"),
    "METEOR-M2-4": ("meteor-m2-4", "Meteor-M N2-4"),
}
_CATALOG_NUMBERS = {"meteor-m2-3": 57166, "meteor-m2-4": 59051}
#: A satellite whose clock differs by more than this from the time of the pass can't be believed.
_MAX_CLOCK_ERROR = dt.timedelta(hours=1)


class MeteorError(Exception):
    """A request that can't be carried out; the message is for the user."""


class MeteorListener(Protocol):
    """Receives what browsers need to know. Called from several threads."""

    def on_meteor(self, state: dict[str, Any]) -> None: ...


class MeteorImage(BaseModel):
    """One image of a pass."""

    model_config = ConfigDict(frozen=True)

    file: str = Field(pattern=r"^[a-z0-9-]{1,80}\.png$")
    channel: int | None = Field(ge=1, le=6)
    label: str = Field(max_length=60)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    #: When each strip of lines was scanned, seconds since 1970, or ``None`` where it is missing.
    times: tuple[float | None, ...] | None = None


class MeteorPass(BaseModel):
    """What is stored with the images of a pass. As in recordings, nothing says where that was."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False)

    recording: str = Field(max_length=255)
    satellite: str | None = Field(max_length=40)
    name: str = Field(max_length=60)
    time: dt.datetime
    freq: float
    #: Thousands of symbols per second: 72 or 80.
    rate: int
    snr_db: float | None
    #: Part of the lines that are missing, 0 to 1.
    missing: float
    #: The satellite flew north, so the first line is the southernmost.
    northbound: bool
    #: CelesTrak's data of the satellite's orbit at that time.
    orbit: str | None
    #: How the instrument looks, as far as SatDump said.
    geometry: Geometry | None = None
    images: tuple[MeteorImage, ...]

    def on_map(self, image: MeteorImage) -> bool:
        """Whether enough is known to place an image on the map."""
        return self.orbit is not None and image.times is not None and image.width == WIDTH

    def image(self, file: str) -> MeteorImage:
        """An image by its file name.

        Raises:
            FileNotFoundError: There is none.
        """
        for image in self.images:
            if image.file == file:
                return image
        raise FileNotFoundError("this image no longer exists")


class MeteorGallery:
    """The folder of received images."""

    def __init__(self, folder: str | Path) -> None:
        self.folder = Path(folder).absolute()

    def workspace(self) -> Path:
        """A new folder for a decoder to work in, where the results can be moved from."""
        self.folder.mkdir(parents=True, exist_ok=True)
        return Path(tempfile.mkdtemp(prefix=_WORK, dir=self.folder))

    def clean(self, older_than_s: float) -> None:
        """Remove what a decoder left behind when the computer was switched off, for example."""
        with contextlib.suppress(OSError):
            for path in self.folder.glob(_WORK + "*"):
                if not path.is_symlink() and time.time() - path.stat().st_mtime > older_than_s:
                    shutil.rmtree(path, ignore_errors=True)

    def _places(self) -> Iterator[Path]:
        try:
            for path in sorted(self.folder.iterdir()):
                hidden = path.name.startswith(".") or not path.name.isprintable()
                if not hidden and path.is_dir() and not path.is_symlink():
                    yield path
        except FileNotFoundError:
            return

    def _place(self, pass_id: str) -> Path:
        for path in self._places():
            if path.name == pass_id:
                return path
        raise FileNotFoundError("these images no longer exist")

    def _read(self, place: Path) -> MeteorPass:
        try:
            return MeteorPass.model_validate_json((place / _INFO).read_bytes())
        except ValidationError as exc:
            raise ValueError("its description is damaged") from exc

    def info(self, pass_id: str) -> MeteorPass:
        """What is stored about a pass.

        Raises:
            FileNotFoundError: Unknown id.
            ValueError: Damaged.
        """
        return self._read(self._place(pass_id))

    def add(self, pass_id: str, info: MeteorPass, sources: list[RawImage], work: Path) -> None:
        """Move images into the gallery, in place of earlier ones of the same pass."""
        new = work / "new"
        new.mkdir()
        for image, source in zip(info.images, sources, strict=True):
            source.path.replace(new / image.file)
        self._preview(new, info)
        (new / _INFO).write_text(info.model_dump_json(), encoding="utf-8")
        with contextlib.suppress(FileNotFoundError):
            self.delete(pass_id)
        new.rename(self.folder / pass_id)

    @staticmethod
    def _preview(place: Path, info: MeteorPass) -> None:
        """Save a small version of the most telling image."""
        from PIL import Image

        best = next((i for i in info.images if i.channel is None), info.images[0])
        with Image.open(place / best.file, formats=["PNG"]) as image:
            small = image.convert("RGB")
            small.thumbnail((_PREVIEW_WIDTH, 4 * _PREVIEW_WIDTH))
            small.save(place / _PREVIEW, format="JPEG", quality=80)

    def list(self) -> list[dict[str, Any]]:
        """Describe the images of all passes, newest first."""
        found = []
        for place in self._places():
            try:
                info = self._read(place)
            except (OSError, ValueError):
                continue
            described = info.model_dump(mode="json", exclude={"orbit", "geometry", "images"})
            images = [
                {**i.model_dump(mode="json", exclude={"times"}), "on_map": info.on_map(i)}
                for i in info.images
            ]
            found.append({"id": place.name, **described, "images": images})
        return sorted(found, key=lambda p: (str(p["time"]), str(p["id"])), reverse=True)

    def file(self, pass_id: str, name: str) -> Path:
        """Path of an image, or of the ``preview.jpg`` of a pass.

        Raises:
            FileNotFoundError: Unknown id or name.
        """
        for e in regular_files(self._place(pass_id), (".png", ".jpg")):
            if e.name == name:
                return Path(e.path)
        raise FileNotFoundError("this image no longer exists")

    def delete(self, pass_id: str) -> None:
        """Delete the images of a pass for good. Files that aren't ours stay."""
        place = self._place(pass_id)
        for e in list(regular_files(place, (".png", _PREVIEW, _INFO))):
            Path(e.path).unlink(missing_ok=True)
        with contextlib.suppress(OSError):  # something else is in it
            place.rmdir()


def _slug(text: str) -> str:
    words = "".join(c if c.isascii() and c.isalnum() else " " for c in text.lower()).split()
    return "-".join(words)[:60] or "image"


def _frequency(info: RecordingInfo, received: PassInfo | None) -> float:
    """Where the signal is.

    Raises:
        ValueError: No weather satellite sends in the recorded band.
    """
    if received is not None and received.type == "lrpt":
        freq = received.freq
    else:
        tuned = receiver_from_recording(info).freq
        freq = min(FREQUENCIES, key=lambda f: abs(f - tuned))
    if not channel_fits(freq, _BANDWIDTH_HZ, info.center_freq, info.sample_rate):
        raise ValueError("it doesn't contain a frequency of the weather satellites")
    return freq


def _received_strips(image: RawImage) -> int:
    """How many strips of an image have something in them."""
    from PIL import Image

    with Image.open(image.path, formats=["PNG"]) as opened:
        lines = np.asarray(np.asarray(opened.convert("L")).any(axis=1))
    strips = lines[: lines.size // LINES_PER_STRIP * LINES_PER_STRIP].reshape(-1, LINES_PER_STRIP)
    return int(strips.any(axis=1).sum())


def _flew_north(orbit: Orbit | None, times: list[float]) -> bool:
    if orbit is None or not times:
        return False
    middle = dt.datetime.fromtimestamp(times[len(times) // 2], dt.UTC)
    return orbit.northbound(middle)


class MeteorService:
    """Decodes recordings, one at a time, and tells browsers how it goes."""

    def __init__(
        self,
        listener: MeteorListener,
        library: RecordingLibrary,
        gallery: MeteorGallery,
        find: Callable[[], str | None] = satdump.find,
        limit_s: float = _LIMIT_S,
    ) -> None:
        self.gallery = gallery
        self._listener = listener
        self._library = library
        self._find = find
        self._limit_s = limit_s
        self._lock = threading.Lock()  # guards the next three
        self._job: dict[str, Any] | None = None
        self._revision = 0
        self._found = False
        self._coast: NDArray[np.float64] | None = None  # read when first needed
        self._coast_lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    def launch(self) -> None:
        """Tell browsers what there is."""
        self.look()

    def close(self) -> None:
        """Stop SatDump if it is running."""
        with self._lock:  # a job that is about to start does so first
            self._cancel.set()
            thread = self._thread
        if thread is not None:
            thread.join(15)

    def look(self) -> bool:
        """See whether SatDump is installed (now). It isn't started for that."""
        found = self._find() is not None
        with self._lock:
            self._found = found
        self._publish()
        return found

    def busy_with(self, recording_id: str) -> bool:
        """Whether this recording is being decoded."""
        with self._lock:
            job = self._job
            return job is not None and job["running"] and job["recording"] == recording_id

    def deleted(self) -> None:
        """Tell browsers that images are gone."""
        with self._lock:
            self._revision += 1
        self._publish()

    def place(self, pass_id: str, file: str) -> Swath:
        """Work out which ground an image shows.

        Raises:
            FileNotFoundError: Unknown image.
            SwathError: It can't be placed.
        """
        info = self.gallery.info(pass_id)
        image = info.image(file)
        number = _CATALOG_NUMBERS.get(info.satellite or "")
        if not info.on_map(image) or info.orbit is None or image.times is None or number is None:
            raise SwathError("Too little is known about this image to place it on the map.")
        try:
            orbit = Orbit.parse(info.orbit, number)
        except ValueError as exc:
            raise SwathError("The stored orbit data is damaged.") from exc
        swath = Swath(orbit, image.times, image.height, info.geometry)
        if abs(swath.time(image.height / 2) - info.time) > _MAX_CLOCK_ERROR:
            raise SwathError("The satellite's clock is wrong, so it isn't known where it was.")
        return swath

    def compare(self, pass_id: str, file: str, map_file: Path) -> Comparison | None:
        """How far the coastlines in an image are from those of the map, if that can be told.

        Raises:
            FileNotFoundError: Unknown image, or no map.
            SwathError: The image can't be placed.
        """
        from PIL import Image

        swath = self.place(pass_id, file)
        with self._coast_lock:
            if self._coast is None:
                self._coast = read_coast(map_file)
            coast = self._coast
        with Image.open(self.gallery.file(pass_id, file), formats=["PNG"]) as image:
            return compare_with_coast(np.asarray(image.convert("L")), swath, coast)

    def decode(self, recording_id: str) -> None:
        """Make images from a recording, in the background.

        Raises:
            MeteorError: Unusable recording, no SatDump, or another recording is being decoded.
        """
        path = self._find()
        if path is None:
            raise MeteorError("SatDump is not installed.")
        try:
            info = self._library.info(recording_id)
            received = PassInfo.of(info)
            freq = _frequency(info, received)
            if info.datatype not in satdump.FORMATS:
                raise ValueError(f"SatDump doesn't know its sample format, {info.datatype}")
            source = self._library.files(recording_id)["data"]
            started = self._library.started(recording_id)
        except (OSError, ValueError) as exc:
            raise MeteorError(f"This recording can't be decoded: {exc}") from exc
        if self._library.free_bytes() < self._library.min_free_bytes:
            raise MeteorError("There is not enough free disk space.")
        snr = info.global_meta.get("radiokit:best_snr_db")
        with self._lock:
            if self._job is not None and self._job["running"]:
                raise MeteorError("Another recording is being decoded.")
            self._cancel.clear()  # (not later: from here on, others can cancel this job)
            self._found = True
            self._job = {
                "recording": recording_id,
                "running": True,
                "step": None,
                "progress": 0.0,
                "rate": None,
                "found": None,
                "cancelled": False,
                "problem": None,
                "snr_db": float(snr) if isinstance(snr, int | float) else None,
            }
            self._thread = threading.Thread(
                target=self._work,
                args=(path, recording_id, info, received, freq, source, started),
                name="radiokit-meteor",
                daemon=True,
            )
            self._thread.start()
        self._publish()

    def cancel(self) -> None:
        """Stop decoding."""
        self._cancel.set()

    # -- decoding (own thread) -------------------------------------------------------------------
    def _work(
        self,
        path: str,
        recording_id: str,
        info: RecordingInfo,
        received: PassInfo | None,
        freq: float,
        source: Path,
        started: dt.datetime,
    ) -> None:
        problem: str | None = None
        found: str | None = None
        work: Path | None = None
        try:
            self.gallery.clean(older_than_s=3 * self._limit_s)
            work = self.gallery.workspace()
            orbit = self._orbit(info, received)
            elements = work / "orbit.txt"
            elements.write_text(orbit.tle() if orbit else "", encoding="ascii")
            program = satdump.examine(path, work)
            for rate in satdump.PIPELINES:
                output = work / str(rate)
                output.mkdir()
                self._update(rate=rate, step=None, progress=0.0)
                arguments = satdump.command(
                    program,
                    rate,
                    source,
                    output,
                    sample_rate=info.sample_rate,
                    datatype=info.datatype,
                    shift_hz=round(info.center_freq - freq),
                    orbit=elements,
                )
                failure: SatDumpError | None = None
                try:
                    if satdump.run(
                        arguments,
                        work,
                        limit_s=self._limit_s,
                        cancel=self._cancel,
                        on_progress=self._progress,
                    ):
                        self._update(cancelled=True)
                        break
                except SatDumpError as exc:
                    failure = exc  # what it had finished by then is still worth having
                results = satdump.read_images(output)
                images = [i for i in results.images if _received_strips(i)]
                if images:
                    name = recording_id.removesuffix(".sigmf-meta")
                    described = self._describe(
                        name, images, results, info, received, orbit, freq, rate, started
                    )
                    self.gallery.add(name, described, images, work)
                    found = name
                    break
                if failure is not None:
                    raise failure
                shutil.rmtree(output, ignore_errors=True)  # it is large
        except SatDumpError as exc:
            log.warning("%s", exc)
            problem = str(exc)
        except Exception as exc:
            log.warning("making images from %s failed: %s", recording_id, exc)
            problem = f"It failed: {getattr(exc, 'strerror', None) or exc}"
        finally:
            if work is not None:
                shutil.rmtree(work, ignore_errors=True)
        with self._lock:
            self._revision += found is not None
        self._update(running=False, step=None, progress=1.0, found=found, problem=problem)

    @staticmethod
    def _orbit(info: RecordingInfo, received: PassInfo | None) -> Orbit | None:
        text = info.global_meta.get("radiokit:orbit")
        if received is None or not isinstance(text, str):
            return None
        try:
            return Orbit.parse(text, received.catalog_number)
        except ValueError:
            return None

    @staticmethod
    def _describe(
        name: str,
        images: list[RawImage],
        results: Results,
        info: RecordingInfo,
        received: PassInfo | None,
        orbit: Orbit | None,
        freq: float,
        rate: int,
        started: dt.datetime,
    ) -> MeteorPass:
        planned = (received.satellite, received.name) if received else (None, "Meteor-M")
        satellite, title = _SATELLITES.get(results.satellite or "", planned)
        if satellite != planned[0]:
            orbit = None  # another one was received than the one whose orbit was stored
        times = [t for t in images[0].times or () if t is not None]
        strips = images[0].height // LINES_PER_STRIP
        used: set[str] = set()
        described = []
        for image in images:
            stem = f"channel-{image.channel}" if image.channel else _slug(image.label)
            while f"{stem}.png" in used:
                stem += "-x"
            used.add(f"{stem}.png")
            described.append(
                MeteorImage(
                    file=f"{stem}.png",
                    channel=image.channel,
                    label=image.label,
                    width=image.width,
                    height=image.height,
                    times=image.times,
                )
            )
        snr = info.global_meta.get("radiokit:best_snr_db")
        return MeteorPass(
            recording=name,
            satellite=satellite,
            name=title,
            time=received.time if received else started,
            freq=freq,
            rate=rate,
            snr_db=float(snr) if isinstance(snr, int | float) else None,
            missing=1 - _received_strips(images[0]) / strips if strips else 0.0,
            northbound=_flew_north(orbit, times),
            orbit=info.global_meta.get("radiokit:orbit") if orbit else None,
            geometry=Geometry.read(results.projection),
            images=tuple(described),
        )

    def _progress(self, step: Step, progress: float) -> None:
        self._update(step=step, progress=progress)

    def _update(self, **changes: Any) -> None:
        with self._lock:
            if self._job is not None:
                self._job = {**self._job, **changes}
        self._publish()

    def _publish(self) -> None:
        with self._lock:
            state = {
                "type": "meteor",
                "satdump": self._found,
                "job": self._job,
                "gallery_rev": self._revision,
            }
            self._listener.on_meteor(state)
