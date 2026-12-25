"""AX.25 frames: who sent something, to whom, through which stations, and what.

Anybody can send anything under any name, so nothing here is certain. All text is shortened, and
characters that can't be printed are replaced.

Reference: AX.25 Link Access Protocol for Amateur Packet Radio, version 2.2 (July 1998), section 3.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["MAX_BYTES", "MIN_BYTES", "Address", "Packet", "clean"]

_ADDRESS = 7
#: Two addresses and the control field.
MIN_BYTES = 2 * _ADDRESS + 1
_MAX_REPEATERS = 8
_MAX_INFO = 256
#: Without the checksum: all addresses, control and protocol fields, and the longest contents.
MAX_BYTES = (2 + _MAX_REPEATERS) * _ADDRESS + 2 + _MAX_INFO

_UI = 0x03
_NO_PROTOCOL = 0xF0
_NOT_NUMBERED = {
    0x2F: "SABM", 0x6F: "SABME", 0x43: "DISC", 0x0F: "DM", 0x63: "UA", 0x87: "FRMR", 0x03: "UI",
    0xAF: "XID", 0xE3: "TEST",
}  # fmt: skip
_SUPERVISORY = ("RR", "RNR", "REJ", "SREJ")


def clean(data: bytes | str, longest: int = _MAX_INFO) -> str:
    """Text that is safe to show: no control characters, nothing invisible, and not too long.

    Bytes should be UTF-8. What isn't is replaced, too.
    """
    text = data if isinstance(data, str) else data.decode("utf-8", "replace")
    words = " ".join(re.split(r"[\r\n\t]+", text)).strip("\0 ")
    return "".join(c if c.isprintable() else "\ufffd" for c in words)[:longest]


@dataclass(frozen=True)
class Address:
    """A station: its callsign, and a number to tell several with the same callsign apart.

    ``repeated``: of a repeater that has already sent the frame on.
    """

    callsign: str
    ssid: int = 0
    repeated: bool = False

    def __str__(self) -> str:
        return self.callsign + (f"-{self.ssid}" if self.ssid else "")

    @classmethod
    def parse(cls, data: bytes) -> Address | None:
        """An address, or ``None`` if a callsign can't look like that."""
        if any(byte & 1 for byte in data[:6]):
            return None
        text = bytes(byte >> 1 for byte in data[:6]).decode("ascii").rstrip(" ")
        if not text or not all(c.isdigit() or "A" <= c <= "Z" for c in text):
            return None
        return cls(text, data[6] >> 1 & 0xF, bool(data[6] & 0x80))


@dataclass(frozen=True)
class Packet:
    """A frame.

    Attributes:
        source, destination: APRS uses the destination for other things than an address.
        path: Repeaters that were asked to send it on. Those that did are marked.
        kind: ``UI`` for APRS and beacons, others when two stations are connected.
        info: The contents, if there are any.
        text: The contents are said to be text, or nothing in particular.
    """

    source: Address
    destination: Address
    path: tuple[Address, ...]
    kind: str
    info: bytes
    text: bool = True

    @classmethod
    def parse(cls, data: bytes) -> Packet | None:
        """Read a frame without its checksum. ``None`` if it isn't one."""
        if not MIN_BYTES <= len(data) <= MAX_BYTES:
            return None
        last = next((i for i, byte in enumerate(data) if byte & 1), 0)
        count, rest = divmod(last + 1, _ADDRESS)
        if rest or not 2 <= count <= 2 + _MAX_REPEATERS:
            return None
        found = [Address.parse(data[i * _ADDRESS :][:_ADDRESS]) for i in range(count)]
        addresses = [a for a in found if a is not None]
        content = data[last + 1 :]
        if len(addresses) < count or not content:
            return None
        control, info, protocol = content[0], content[1:], _NO_PROTOCOL
        if control & 3 == 3:
            kind = _NOT_NUMBERED.get(control & 0xEF, "U")
        else:
            kind = _SUPERVISORY[control >> 2 & 3] if control & 1 else "I"
        if kind in ("UI", "I"):
            if not info:
                return None
            protocol, info = info[0], info[1:]
        destination, source, *path = addresses
        return cls(source, destination, tuple(path), kind, info, protocol == _NO_PROTOCOL)

    @property
    def route(self) -> str:
        """The path as it is usually written: ``*`` after the last station that sent it on."""
        done = max((i for i, a in enumerate(self.path) if a.repeated), default=-1)
        return ",".join(f"{a}{'*' if i == done else ''}" for i, a in enumerate(self.path))

    @property
    def repeaters(self) -> tuple[str, ...]:
        """The stations that sent it on."""
        return tuple(str(a) for a in self.path if a.repeated)

    @property
    def content(self) -> str:
        """The contents as text that is safe to show."""
        return clean(self.info)

    def __str__(self) -> str:
        route = "".join(f",{part}" for part in self.route.split(",") if part)
        kind = "" if self.kind == "UI" else f" <{self.kind}>"
        return f"{self.source}>{self.destination}{route}:{kind}{self.content}"
