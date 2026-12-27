"""Run rtl_433, a separate program that decodes the signals of hundreds of wireless sensors.

`rtl_433 <https://github.com/merbanan/rtl_433>`_ is optional and not part of radiokit. How it
behaves was tried with versions 23.11 and 25.12.

**It never opens the dongle.** ``-r cs16:-`` makes it read samples from its standard input, and
nothing else. It prints one line of JSON per message as soon as a transmission has ended.

**No settings of others.** It would read an ``rtl_433.conf`` in the current folder, in the user's
or in the system's, and that could make it send data over the network or write files. Naming a file
with ``-c`` stops it from looking for any: it gets an empty one. It runs in a folder of its own with
few environment variables, as it can also take a user name and password for MQTT from there.

**No remote controls, keys and alarm systems.** Their decoders are switched off, as are those for
the meters of utilities, which would tell what the neighbours consume.
"""

from __future__ import annotations

import contextlib
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

__all__ = ["INSTALL_HINT", "Program", "Rtl433", "Rtl433Error", "examine", "find", "unwanted"]

INSTALL_HINT = "sudo apt install rtl-433"

_ASK_TIMEOUT_S = 10.0
_STOP_TIMEOUT_S = 2.0
#: A program that takes no samples for so long hangs.
_HANG_S = 5.0
#: Above 800 MHz, rtl_433 takes its own default for not having been told a rate, and uses 1 MS/s
#: instead. Nothing would be decoded. One sample per second more makes no difference otherwise.
_DEFAULT_RATE = 250_000
#: Longer lines are no messages. Real ones have some hundred bytes.
_MAX_LINE = 16_384
#: Lines waiting to be fetched, before old ones are dropped.
_MAX_LINES = 500

#: A line of ``-R help``: ``[43]* Name of the device``. The star is for those switched off anyway.
_PROTOCOL = re.compile(r"^\s*\[(\d+)\](\*?)\s*(.+?)\s*$", re.MULTILINE)
_VERSION = re.compile(r"version (\d[\w.+-]{0,30})")
#: What isn't decoded, by words in those names.
_UNWANTED = re.compile(
    # Remote controls, keys and other things that switch something
    r"\bremotes?\b(?! te| th)|\bswitch\b|doorbell|\bcar key|key ?fob|keyless|keeloq|\bgates?\b"
    r"|curtain|shutter|\bfan\b|\bx10\b|x3d|insteon|radiohead|somfy|nexa\b|blyss|intertechno"
    r"|lightwaverf|rf-tech|quhwa|cardin|fs20|funkbus|sc226x|quinetic|enocean|color effects"
    # Alarm systems
    r"|\bsecurity\b|alarm|door/window|\bcontact(?! sensor b5023)|motion|\bpir\b|\bsmoke\b|risco"
    r"|visonic"
    # Meters of utilities
    r"|\bert\b|consumption message|m-bus|water meter|flow meter|water utility|gridstream|\bmetra\b"
    # No sensors
    r"|\bant\b|shot timer|ibis",
    re.IGNORECASE,
)


class Rtl433Error(Exception):
    """rtl_433 could not do its work; the message is for the user."""


@dataclass(frozen=True)
class Program:
    """An installed rtl_433.

    Attributes:
        switched_off: Numbers of the decoders that it must not use.
    """

    path: str
    version: str | None
    switched_off: tuple[int, ...]


def find() -> str | None:
    """Where rtl_433 is installed, if it is."""
    return shutil.which("rtl_433")


def unwanted(name: str) -> bool:
    """Whether a decoder is for something other than sensors, by its name."""
    return _UNWANTED.search(name) is not None


def _environment(folder: Path) -> dict[str, str]:
    keep = ("PATH", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "SYSTEMROOT")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    home = str(folder)
    return env | {"HOME": home, "XDG_CONFIG_HOME": home, "APPDATA": home, "TMPDIR": home}


def examine(path: str) -> Program:
    """Ask an installed rtl_433 for its version and its decoders.

    Raises:
        Rtl433Error: It doesn't start, or its answer is not understood.
    """
    try:
        changed = Path(path).stat().st_mtime_ns
    except OSError as exc:
        raise Rtl433Error(f"rtl_433 could not be started: {exc.strerror or exc}") from exc
    return _examine(path, changed)


@lru_cache(maxsize=4)
def _examine(path: str, _changed: int) -> Program:
    def ask(folder: Path, *arguments: str) -> str:
        done = subprocess.run(
            [path, "-c", str(_empty_settings(folder)), *arguments],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=folder,
            env=_environment(folder),
            timeout=_ASK_TIMEOUT_S,
            check=False,
        )
        return done.stdout.decode("utf-8", "replace")

    try:
        with tempfile.TemporaryDirectory(prefix="radiokit-") as name:
            version = _VERSION.search(ask(Path(name), "-V"))
            protocols = _PROTOCOL.findall(ask(Path(name), "-R", "help"))
    except subprocess.TimeoutExpired as exc:
        raise Rtl433Error("rtl_433 could not be started: it does not answer.") from exc
    except OSError as exc:
        raise Rtl433Error(f"rtl_433 could not be started: {exc.strerror or exc}") from exc
    if not protocols:
        # Without the list, remote controls couldn't be switched off.
        raise Rtl433Error("This version of rtl_433 is not supported: its help is unfamiliar.")
    off = tuple(int(n) for n, star, name in protocols if not star and unwanted(name))
    return Program(path, version[1] if version else None, off)


def _empty_settings(folder: Path) -> Path:
    path = folder / "empty.conf"
    path.touch()
    return path


class Rtl433:
    """rtl_433 while it runs. Used by one thread.

    Args:
        program: See :func:`examine`.
        freq: Middle of the band that is fed, in Hz. Only used by rtl_433 for what it reports.
        rate: Samples per second.
        hang_s: Seconds without taking samples after which it is given up.

    Raises:
        Rtl433Error: It could not be started.
    """

    def __init__(self, program: Program, freq: float, rate: float, hang_s: float = _HANG_S) -> None:
        self._hang_s = hang_s
        self._folder = tempfile.TemporaryDirectory(prefix="radiokit-", ignore_cleanup_errors=True)
        folder = Path(self._folder.name)
        self._lines: deque[bytes] = deque(maxlen=_MAX_LINES)
        self._said: deque[str] = deque(maxlen=5)  # to explain a failure
        #: Lines that were too long.
        self.oversized = 0
        try:
            self._process = subprocess.Popen(
                self.command(program, freq, rate, _empty_settings(folder)),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=folder,
                env=_environment(folder),
                start_new_session=True,  # Ctrl+C is for radiokit, which then ends it
                bufsize=0,
            )
        except OSError as exc:
            self._folder.cleanup()
            raise Rtl433Error(f"rtl_433 could not be started: {exc.strerror or exc}") from exc
        assert self._process.stdin is not None
        if sys.platform != "win32":
            os.set_blocking(self._process.stdin.fileno(), False)
        self._readers = [
            threading.Thread(target=read, name="radiokit-rtl433", daemon=True)
            for read in (self._read_messages, self._read_complaints)
        ]
        for reader in self._readers:
            reader.start()

    @staticmethod
    def command(program: Program, freq: float, rate: float, settings: Path) -> list[str]:
        """What is run."""
        if round(rate) == _DEFAULT_RATE:
            rate = _DEFAULT_RATE + 1
        return [
            program.path,
            *("-c", str(settings)),  # must come first
            *("-r", "cs16:-"),
            *("-s", f"{rate:.0f}"),
            *("-f", f"{freq:.0f}"),
            *("-F", "json"),
            *("-M", "level"),
            *("-M", "protocol"),
            # Otherwise signals below about -15 dBFS are ignored, however clear they are.
            *("-Y", "autolevel"),
            # Above 800 MHz it would use its other detector. At 512 kS/s that one finds as many of
            # the real FSK sensors that were tried, but none of the simulated ones with OOK.
            *("-Y", "classic"),
            *(x for number in program.switched_off for x in ("-R", f"-{number}")),
        ]

    # -- reading (own threads) -------------------------------------------------------------------
    def _read_messages(self) -> None:
        assert self._process.stdout is not None
        whole = True  # what comes next is the beginning of a line
        with contextlib.suppress(OSError, ValueError), self._process.stdout as out:
            pending = b""
            while data := out.read(65_536):  # (as much as there is)
                *lines, pending = (pending + data).split(b"\n")
                for line in lines:
                    if whole and len(line) <= _MAX_LINE:
                        self._lines.append(line)
                    else:
                        self.oversized += whole
                    whole = True
                if len(pending) > _MAX_LINE:
                    self.oversized += whole
                    pending, whole = b"", False

    def _read_complaints(self) -> None:
        assert self._process.stderr is not None
        with contextlib.suppress(OSError, ValueError), self._process.stderr as err:
            while data := err.read(4096):
                for line in data.decode("utf-8", "replace").splitlines():
                    text = "".join(c for c in line if c.isprintable()).strip()[:200]
                    if text and "Use " not in text and " version " not in text:
                        self._said.append(text)

    # -- used by the owner -----------------------------------------------------------------------
    def feed(self, data: bytes) -> None:
        """Hand over samples. Waits while the program is busy.

        Raises:
            Rtl433Error: It has ended, or hangs.
        """
        pipe = self._process.stdin
        assert pipe is not None
        rest = memoryview(data)
        deadline = time.monotonic() + self._hang_s
        while rest:
            try:
                written = pipe.write(rest)
            except (OSError, ValueError) as exc:
                raise Rtl433Error(self._why()) from exc
            if written:
                rest = rest[written:]
                deadline = time.monotonic() + self._hang_s
            elif time.monotonic() > deadline:
                raise Rtl433Error("rtl_433 doesn't respond.")
            else:
                select.select([], [pipe], [], 0.1)

    def lines(self) -> list[bytes]:
        """What it has printed since the last call."""
        found = []
        while self._lines:
            found.append(self._lines.popleft())
        return found

    def finish(self) -> list[bytes]:
        """No more samples follow: wait for the last messages, and end it."""
        with contextlib.suppress(OSError):
            if self._process.stdin is not None:
                self._process.stdin.close()
        with contextlib.suppress(subprocess.TimeoutExpired):
            self._process.wait(_STOP_TIMEOUT_S)
        self.close()
        return self.lines()

    def close(self) -> None:
        """End it, whatever it is doing. Safe to call twice."""
        self._send("SIGTERM")
        try:
            self._process.wait(_STOP_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            self._send("SIGKILL")
            self._process.wait()
        with contextlib.suppress(OSError):
            if self._process.stdin is not None:
                self._process.stdin.close()
        for reader in self._readers:
            reader.join(_STOP_TIMEOUT_S)
        self._folder.cleanup()

    def _send(self, name: str) -> None:
        """Send a signal to it and what it may have started."""
        if self._process.poll() is not None:
            return
        with contextlib.suppress(ProcessLookupError, PermissionError):
            if sys.platform == "win32":
                self._process.kill()
            else:
                os.killpg(self._process.pid, getattr(signal, name))

    def _why(self) -> str:
        """Why it has ended by itself."""
        with contextlib.suppress(subprocess.TimeoutExpired):
            self._process.wait(_STOP_TIMEOUT_S)
        self._readers[1].join(_STOP_TIMEOUT_S)
        reason = f": {self._said[-1]}" if self._said else "."
        return f"rtl_433 ended unexpectedly{reason}"
