"""Run SatDump, a separate program that turns recordings of weather satellites into images.

`SatDump <https://github.com/SatDump/SatDump>`_ is optional and not part of radiokit. How it is
started differs between versions, so its own help is asked first:

- version 1: ``satdump PIPELINE baseband INPUT FOLDER --samplerate ...``
- version 2: ``satdump pipeline PIPELINE baseband INPUT FOLDER --samplerate ...``

**What it is given.** Arguments as a list, no shell. A home folder of its own, because its settings
may contain the user's location, and what it writes there is deleted. It is never told the location.

**No network.** At every start it would download orbit data. It gets the orbit that is stored
with the recording instead, and a proxy that doesn't exist, so that nothing is requested.

**Success** can't be told from its exit code, which is 0 even for an unknown pipeline. What counts
is whether there are images, which :func:`read_images` looks for.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from radiokit.server import cbor
from radiokit.server.recordings import regular_files

__all__ = [
    "LINES_PER_STRIP",
    "PIPELINES",
    "Program",
    "RawImage",
    "Results",
    "SatDumpError",
    "Step",
    "command",
    "examine",
    "find",
    "read_images",
    "run",
]

#: By symbol rate, in thousands per second. Which one a satellite uses is changed now and then.
PIPELINES = {72: "meteor_m2-x_lrpt", 80: "meteor_m2-x_lrpt_80k"}
#: What SatDump calls the sample formats of SigMF.
FORMATS = {"cu8": "cu8", "ci8": "cs8", "ci16_le": "cs16", "cf32_le": "cf32"}
#: The instrument sends images in strips of this many lines, each with one time.
LINES_PER_STRIP = 8
_WIDTH = 1568
_MAX_LINES = 160_000
_MAX_PRODUCT_BYTES = 64 * 1024 * 1024
_HELP_TIMEOUT_S = 60.0
_STOP_TIMEOUT_S = 5.0
#: Nothing listens there: requests fail at once.
_NO_PROXY_THERE = "http://127.0.0.1:9"

Step = Literal["demodulating", "decoding", "images"]
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_PROGRESS = re.compile(r"Progress\s+(\d+(?:\.\d+)?)\s*%")
_VERSION = re.compile(r"SatDump v?(\d[\w.+-]{0,30})")
#: Made by SatDump from other images: with its own map, on a map, or stretched.
_DERIVED = re.compile(r"_(corrected|map|projected)(\.|_)")


class SatDumpError(Exception):
    """SatDump could not do its work; the message is for the user."""


@dataclass(frozen=True)
class Program:
    """An installed SatDump."""

    path: str
    version: str | None
    #: Version 2: what to do is a subcommand.
    subcommands: bool


def find() -> str | None:
    """Where SatDump is installed, if it is."""
    return shutil.which("satdump")


def _environment(folder: Path) -> dict[str, str]:
    keep = ("PATH", "LANG", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "SYSTEMROOT")
    home = folder / "home"
    home.mkdir(exist_ok=True)
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env |= {"HOME": str(home), "APPDATA": str(home), "TMPDIR": str(home)}
    for name in ("http_proxy", "https_proxy", "all_proxy"):
        env |= {name: _NO_PROXY_THERE, name.upper(): _NO_PROXY_THERE}
    return env


def examine(path: str, folder: Path) -> Program:
    """Ask an installed SatDump which version it is and how it wants to be called.

    Raises:
        SatDumpError: It doesn't start, or its help is not understood.
    """

    def ask(argument: str) -> str:
        done = subprocess.run(
            [path, argument],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=folder,
            env=_environment(folder),
            timeout=_HELP_TIMEOUT_S,
            check=False,
        )
        return _ANSI.sub("", done.stdout.decode("utf-8", "replace"))

    try:
        usage = ask("--help")
        subcommands = re.search(r"^\s*pipeline\b", usage, re.MULTILINE) is not None
        if not subcommands and "[input_level]" not in usage:
            raise SatDumpError("This version of SatDump is not supported: its help is unfamiliar.")
        version = _VERSION.search(usage if subcommands else ask("version"))
    except (OSError, subprocess.TimeoutExpired) as exc:
        reason = "it does not answer" if isinstance(exc, subprocess.TimeoutExpired) else exc
        raise SatDumpError(f"SatDump could not be started: {reason}") from exc
    return Program(path, version[1] if version else None, subcommands)


def command(
    program: Program,
    rate: int,
    source: Path,
    output: Path,
    *,
    sample_rate: float,
    datatype: str,
    shift_hz: int,
    orbit: Path,
) -> list[str]:
    """The arguments to decode a recording.

    ``shift_hz`` moves the signal to the middle of the recorded band. ``orbit`` is a file with the
    satellite's orbit; it may be empty.
    """
    options = {
        "samplerate": f"{sample_rate:.0f}",
        "baseband_format": FORMATS[datatype],
        "freq_shift": str(shift_hz),
    }
    work = [PIPELINES[rate], "baseband", str(source), str(output)]
    if program.subcommands:
        # (As one word, or a negative number would be taken for an option.)
        return [program.path, "pipeline", *work, *(f"--{k}={v}" for k, v in options.items())]
    options["tle_override"] = str(orbit)
    return [program.path, *work, *(x for k, v in options.items() for x in (f"--{k}", v))]


def _step(line: str) -> Step:
    if "SNR" in line:
        return "demodulating"
    return "decoding" if "Viterbi" in line or "Deframer" in line else "images"


def _stop(process: subprocess.Popen[bytes]) -> None:
    """End a program and everything it has started."""

    def send(name: str) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            if sys.platform == "win32":
                process.kill()
            else:
                os.killpg(process.pid, getattr(signal, name))

    send("SIGTERM")
    try:
        process.wait(_STOP_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        pass
    finally:
        send("SIGKILL")
        process.wait()


def run(
    arguments: Sequence[str],
    folder: Path,
    *,
    limit_s: float,
    cancel: threading.Event,
    on_progress: Callable[[Step, float], None] = lambda *_: None,
) -> bool:
    """Run SatDump with the lowest priority and wait for it. Returns whether it was cancelled.

    Raises:
        SatDumpError: It could not be started, took too long, or gave up.
    """
    nice = shutil.which("nice")
    last: deque[str] = deque(maxlen=20)  # what it said, to explain a failure

    def listen(process: subprocess.Popen[bytes]) -> None:
        assert process.stdout is not None
        while raw := process.stdout.readline(4096):
            line = _ANSI.sub("", raw.decode("utf-8", "replace")).strip()
            if m := _PROGRESS.search(line):
                on_progress(_step(line), min(1.0, float(m[1]) / 100))
            elif line:
                last.append(line)

    try:
        process = subprocess.Popen(
            [nice, "-n", "19", *arguments] if nice else list(arguments),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=folder,
            env=_environment(folder),
            start_new_session=True,
        )
    except OSError as exc:
        raise SatDumpError(f"SatDump could not be started: {exc.strerror or exc}") from exc
    listener = threading.Thread(target=listen, args=(process,), daemon=True)
    listener.start()
    deadline = time.monotonic() + limit_s
    try:
        while process.poll() is None:
            if cancel.wait(0.1):
                return True
            if time.monotonic() > deadline:
                raise SatDumpError(f"SatDump was stopped after {limit_s / 60:.0f} minutes.")
    finally:
        if process.poll() is None:
            _stop(process)
        listener.join(_STOP_TIMEOUT_S)
        if process.stdout is not None and not listener.is_alive():
            process.stdout.close()
    said = list(last)
    if missing := next((s for s in said if "does not exist" in s), None):
        raise SatDumpError(f"SatDump: {_printable(missing)}")
    if process.returncode != 0:
        reason = f": {_printable(said[-1])}" if said else "."
        raise SatDumpError(f"SatDump failed (code {process.returncode}){reason}")
    return cancel.is_set()


def _printable(text: str, limit: int = 200) -> str:
    return "".join(c for c in text if c.isprintable())[:limit]


# -- results -------------------------------------------------------------------------------------
@dataclass(frozen=True)
class RawImage:
    """An image as SatDump left it."""

    path: Path
    #: 1 to 6, or ``None`` for an image made from several.
    channel: int | None
    label: str
    width: int
    height: int
    #: When each strip was scanned, in seconds since 1970, or ``None`` where it is missing.
    times: tuple[float | None, ...] | None


@dataclass(frozen=True)
class Results:
    """What SatDump found."""

    images: tuple[RawImage, ...]
    #: Which satellite sent them, by its own account, e.g. ``METEOR-M2-3``.
    satellite: str | None
    #: How the instrument looks, in SatDump's own words (``projection_cfg``).
    projection: Any = None


def _times(value: Any) -> tuple[float | None, ...] | None:
    if not isinstance(value, list) or not value:
        return None
    ok = (int, float)
    return tuple(float(t) if isinstance(t, ok) and 0 < t < 1e11 else None for t in value)


def _size(path: Path) -> tuple[int, int] | None:
    """Width and height of a usable image. Reads only the beginning of the file."""
    from PIL import Image

    try:
        with Image.open(path, formats=["PNG"]) as image:
            width, height = image.size
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        return None
    return (width, height) if width == _WIDTH and 0 < height <= _MAX_LINES else None


def _composite_label(name: str) -> str:
    stem = re.sub(r"^(rgb_)?msu[_-]mr_(rgb_)?", "", name.removesuffix(".png"), flags=re.I)
    return _printable(stem.replace("_", " "), 60) or "Composite"


def read_images(folder: Path) -> Results:
    """Find the images in SatDump's output folder. None at all is a normal result."""
    place = folder / "MSU-MR"
    files = {e.name: Path(e.path) for e in regular_files(place, (".png",))}
    described: list[Any] = []
    projection: Any = None
    with contextlib.suppress(OSError, ValueError, AttributeError):
        product = place / "product.cbor"
        if product.stat().st_size <= _MAX_PRODUCT_BYTES:
            content = cbor.loads(product.read_bytes())
            described = content.get("images") or []
            projection = content.get("projection_cfg")
    shared = projection.get("timestamps") if isinstance(projection, dict) else None  # version 2
    images: list[RawImage] = []
    channels: set[str] = set()
    for entry in described if isinstance(described, list) else []:
        if not isinstance(entry, dict):
            continue
        name, number = str(entry.get("file")), str(entry.get("name"))
        channels.add(name)
        size = _size(files[name]) if name in files else None
        if size is None or not re.fullmatch("[1-6]", number):
            continue
        times = _times(entry.get("timestamps", shared))
        if times is not None and len(times) * LINES_PER_STRIP != size[1]:
            times = None
        images.append(RawImage(files[name], int(number), f"Channel {number}", *size, times))
    images.sort(key=lambda i: i.channel or 0)

    # Composites begin with the first strip that all channels have, and end with the last.
    known = [i.times for i in images if i.times]
    common: tuple[float | None, ...] | None = None
    if images and len(known) == len(images):
        in_all = set.intersection(*(set(t) for t in known))
        common = tuple(t for t in known[0] if t in in_all)
    for name, path in sorted(files.items()):
        if name in channels or _DERIVED.search(name) or (size := _size(path)) is None:
            continue
        options = [common, *known]
        times = next((t for t in options if t and len(t) * LINES_PER_STRIP == size[1]), None)
        images.append(RawImage(path, None, _composite_label(name), *size, times))

    satellite = None
    with contextlib.suppress(OSError, ValueError, AttributeError):
        satellite = json.loads((folder / "dataset.json").read_text("utf-8")).get("satellite")
    sender = _printable(satellite, 40) if isinstance(satellite, str) else None
    return Results(tuple(images), sender, projection)
