"""Simulated senders of packets (AX.25 and APRS)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from radiokit.dsp.types import Float64Array
from radiokit.sources.simulated.emitters import TWO_PI, Emitter

__all__ = ["PacketTraffic", "packets"]


_PACKET_RATE = 48_000
_PACKET_DEVIATION_HZ = 3e3


@lru_cache(maxsize=32)
def _packet_phase(frame: bytes) -> np.ndarray:
    """Phase of a transmission in radians, :data:`_PACKET_RATE` times per second."""
    from radiokit.packet.encoder import audio

    sound = audio(frame, _PACKET_RATE)
    return np.asarray(TWO_PI * _PACKET_DEVIATION_HZ * np.cumsum(sound) / _PACKET_RATE)


@dataclass
class PacketTraffic(Emitter):
    """Packets (see :mod:`radiokit.packet`) that a satellite sends on, one after the other.

    Attributes:
        freq: Carrier frequency (Hz).
        frames: Without checksum. They are sent in turn, over and over.
        every_s: From the start of one to the start of the next. No frame may take longer.
        offset_hz: Error of the transmitter's frequency, or Doppler shift.
    """

    freq: float
    frames: Sequence[bytes]
    every_s: float = 3.0
    power_dbfs: float = -28.0
    offset_hz: float = 0.0

    def __post_init__(self) -> None:
        self.bandwidth = 2 * (_PACKET_DEVIATION_HZ + 2.2e3)

    def baseband(self, t: Float64Array) -> np.ndarray:
        out = np.zeros(t.size, dtype=np.complex128)
        if t.size == 0:
            return out
        for n in range(max(0, int(t[0] // self.every_s)), int(t[-1] // self.every_s) + 1):
            phase = _packet_phase(self.frames[n % len(self.frames)])
            start = n * self.every_s
            i, j = np.searchsorted(t, (start, start + phase.size / _PACKET_RATE))
            at = t[i:j] - start
            angle = np.interp(at * _PACKET_RATE, np.arange(phase.size), phase)
            out[i:j] = np.exp(1j * (angle + TWO_PI * self.offset_hz * at))
        return out


def packets() -> list[bytes]:
    """Invented stations, relayed by an invented satellite. No callsign begins like these."""
    from radiokit.packet import encoder as enc

    via = "SIMSAT*"
    mobile, contents = enc.mic_e(50.85, 4.35, course=88, speed_kn=37)
    return [
        enc.frame("TEST1", "CQ", via, "=" + enc.position(52.2, 0.12) + "Simulated, not real"),
        enc.frame("DEMO2-9", mobile, via, contents + b"Invented car"),
        enc.frame("SIMSAT", "CQ", "", ">Simulated satellite"),
        enc.frame("MOCK3-7", "APRS", via, "!" + enc.position(48.86, 2.35, "/[") + "/A=000115Hi!"),
        enc.frame("TEST1", "CQ", via, ":DEMO2-9  :Hello from the simulation{1"),
        enc.frame("FAKE4", "APRS", via, ";BALLOON  *251200z" + enc.position(47.4, 8.5, "/O")),
        enc.frame("NOPOS5", "CQ", via, "No position here"),
    ]
