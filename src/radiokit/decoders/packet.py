"""Packet radio decoder: who sends what at 1200 bit/s, with positions from APRS.

Finding and reading packets is in :mod:`radiokit.packet`. Anybody can send anything under any name.
"""

from __future__ import annotations

from typing import Any

from radiokit.decoders.base import Decoder, Detection, register_decoder
from radiokit.dsp.types import ComplexArray, FloatArray
from radiokit.packet.aprs import Report
from radiokit.packet.ax25 import Packet
from radiokit.packet.demod import MIN_AUDIO_RATE, MIN_SAMPLE_RATE, Frame, FrameFinder

__all__ = ["DEFAULT_SEARCH_HZ", "PacketDecoder"]

#: Doppler shift of a low satellite at 437 MHz.
DEFAULT_SEARCH_HZ = 11e3


@register_decoder
class PacketDecoder(Decoder):
    """Packet radio (AX.25, 1200 bit/s AFSK) with APRS positions, as relayed by the ISS.

    Args:
        sample_rate: IQ sample rate.
        offset_hz: Position of the signal relative to the center of the IQ.
        search_hz: How far from there it can be, because of Doppler shift or a dongle that is off.
            Less takes less computing.
    """

    name = "packet"
    description = "Packet radio: AX.25 and APRS, 1200 bit/s (e.g. relayed by the ISS)"
    default_preset = "iss_packet"
    min_sample_rate = MIN_SAMPLE_RATE

    def __init__(
        self, sample_rate: float, offset_hz: float = 0.0, search_hz: float = DEFAULT_SEARCH_HZ
    ) -> None:
        super().__init__(sample_rate)
        self._finder = FrameFinder(sample_rate, offset_hz, search_hz)

    @classmethod
    def for_audio(cls, sample_rate: float, **_ignored: Any) -> PacketDecoder:
        """A decoder for audio that has already been demodulated."""
        if sample_rate < MIN_AUDIO_RATE:
            raise ValueError(f"packets need audio with at least {MIN_AUDIO_RATE:g} samples/s")
        self = cls.__new__(cls)
        self.sample_rate = float(sample_rate)
        self._finder = FrameFinder.for_audio(sample_rate)
        return self

    def reset(self) -> None:
        self._finder.reset()

    def skip(self, samples: int) -> None:
        self._finder.skip(samples)

    def process(self, iq: ComplexArray) -> list[Detection]:
        return self._read(self._finder.process(iq))

    def process_audio(self, audio: FloatArray) -> list[Detection]:
        return self._read(self._finder.process(audio))

    def flush(self) -> list[Detection]:
        return self._read(self._finder.flush())

    def _read(self, frames: list[Frame]) -> list[Detection]:
        packets = ((frame, Packet.parse(frame.data)) for frame in frames)
        return [self._detection(frame, packet) for frame, packet in packets if packet is not None]

    def _detection(self, frame: Frame, packet: Packet) -> Detection:
        report = Report.parse(packet)
        fields: dict[str, Any] = {
            "source": str(packet.source),
            "destination": str(packet.destination),
            "path": packet.route,
            "repeaters": list(packet.repeaters),
            "kind": packet.kind,
            "content": packet.content,
            "report": report.kind,
            "name": report.name,
            "gone": report.gone,
            "latitude": report.latitude,
            "longitude": report.longitude,
            "within_km": report.within_km,
            "symbol": report.symbol,
            "course": report.course,
            "speed_kn": report.speed_kn,
            "altitude_m": report.altitude_m,
            "to": report.to,
            "text": report.text,
            "signal_db": frame.signal_db,
            "offset_hz": frame.offset_hz,
        }
        time_s = frame.sample_index / self.sample_rate
        return Detection(self.name, frame.sample_index, time_s, _summary(packet, report), fields)


def _summary(packet: Packet, report: Report) -> str:
    parts = [str(packet)]
    if report.latitude is not None:
        parts.append(f"[{report.name or packet.source} at {report.latitude:.4f}, "
                     f"{report.longitude:.4f}]")  # fmt: skip
    return "  ".join(parts)
