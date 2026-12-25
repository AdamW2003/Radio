"""Make packets, for the simulated radio and tests. radiokit never transmits."""

from __future__ import annotations

import math

import numpy as np

from radiokit.dsp.types import ComplexArray, Float64Array
from radiokit.hdlc import FLAG, frame_bits, nrzi
from radiokit.packet.demod import BIT_RATE, MARK_HZ, SPACE_HZ

__all__ = ["audio", "frame", "mic_e", "modulate", "position"]


def frame(
    source: str, destination: str, path: str = "", info: bytes | str = b"", control: int = 0x03
) -> bytes:
    """A frame without its checksum. ``path``: ``"RS0ISS*,WIDE2-1"``, ``*`` after those that have
    already sent it on."""

    def address(text: str, command: bool = False) -> bytes:
        callsign, _, ssid = text.removesuffix("*").partition("-")
        head = bytes(ord(c) << 1 for c in callsign.ljust(6))
        return head + bytes([0x60 | int(ssid or 0) << 1 | 0x80 * (command or text.endswith("*"))])

    parts = [address(destination, True), address(source)]
    parts += [address(repeater) for repeater in path.split(",") if repeater]
    parts[-1] = parts[-1][:-1] + bytes([parts[-1][-1] | 1])
    content = info.encode() if isinstance(info, str) else info
    return b"".join(parts) + bytes([control, 0xF0]) + content


def position(latitude: float, longitude: float, symbol: str = "/-") -> str:
    """A plain position, as in the contents of a packet."""

    def part(value: float, digits: int, signs: str) -> str:
        hundredths = round(abs(value) * 6000)
        degrees, rest = divmod(hundredths, 6000)
        return f"{degrees:0{digits}}{rest // 100:02}.{rest % 100:02}{signs[value < 0]}"

    return part(latitude, 2, "NS") + symbol[0] + part(longitude, 3, "EW") + symbol[1]


def mic_e(
    latitude: float, longitude: float, *, course: int = 0, speed_kn: int = 0, symbol: str = "/>"
) -> tuple[str, bytes]:
    """Destination address and contents for a position as Kenwood and Yaesu radios send it."""
    north, east = latitude >= 0, longitude >= 0
    degrees, rest = divmod(round(abs(latitude) * 6000), 6000)
    digits = f"{degrees:02}{rest:04}"
    degrees, rest = divmod(round(abs(longitude) * 6000), 6000)
    far = degrees >= 100 or degrees < 10

    def letter(digit: str, on: bool) -> str:
        return chr(ord(digit) + 32) if on else digit

    destination = digits[:3] + "".join(
        letter(d, on) for d, on in zip(digits[3:], (north, far, not east), strict=True)
    )
    if degrees < 10:
        degrees += 90
    elif degrees >= 110:
        degrees -= 100
    elif degrees >= 100:
        degrees -= 20
    minutes, hundredths = divmod(rest, 100)
    numbers = (
        degrees,
        minutes + 60 * (minutes < 10),
        hundredths,
        speed_kn // 10,
        speed_kn % 10 * 10 + course // 100,
        course % 100,
    )
    return destination, b"`" + bytes(n + 28 for n in numbers) + symbol[::-1].encode()


def audio(
    data: bytes,
    sample_rate: float,
    *,
    flags: int = 45,
    bit_rate: float = BIT_RATE,
    twist_db: float = 0.0,
    check: bytes | None = None,
) -> Float64Array:
    """The two tones for a frame, with amplitude 1.

    ``flags`` before the frame let receivers get in step. ``twist_db``: how much stronger the
    higher tone is, half of it up and half of it down. ``check`` replaces the checksum.
    """
    levels = nrzi(FLAG * flags + frame_bits(data, check) + FLAG)
    n = math.floor(len(levels) * sample_rate / bit_rate)
    high = levels[np.minimum((np.arange(n) * bit_rate / sample_rate).astype(int), len(levels) - 1)]
    frequency = np.where(high > 0, SPACE_HZ, MARK_HZ)
    strength = 10 ** (np.where(high > 0, twist_db, -twist_db) / 40)
    out: Float64Array = strength * np.sin(2 * np.pi * np.cumsum(frequency) / sample_rate)
    return out


def modulate(
    data: bytes, sample_rate: float, *, deviation_hz: float = 3e3, **options: float
) -> ComplexArray:
    """The FM transmission of a frame, around 0 Hz and with amplitude 1."""
    sound = audio(data, sample_rate, **options)  # type: ignore[arg-type]
    phase = 2 * np.pi * deviation_hz * np.cumsum(sound) / sample_rate
    return np.asarray(np.exp(1j * phase), dtype=np.complex64)
