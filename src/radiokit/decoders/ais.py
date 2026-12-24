"""AIS decoder: position, course and name of ships, from both channels near 162 MHz.

Finding and reading messages is in :mod:`radiokit.ais`. Each message is reported by itself; putting
together what one ship sends in several is up to the user of the decoder.
"""

from __future__ import annotations

from typing import Any

from radiokit.ais.demod import FREQ_HZ, MIN_SAMPLE_RATE, Frame, FrameFinder
from radiokit.ais.message import AID_TYPES, MESSAGE_TYPES, STATUS_NAMES, Message, ship_type_name
from radiokit.ais.sentence import to_sentences
from radiokit.decoders.base import Decoder, Detection, register_decoder
from radiokit.dsp.types import ComplexArray

__all__ = ["AisDecoder"]


@register_decoder
class AisDecoder(Decoder):
    """AIS messages from ships, on 161.975 and 162.025 MHz at the same time.

    Args:
        sample_rate: IQ sample rate; 288 kS/s is best.
        center_freq: What the radio is tuned to. Both channels have to be in the band.
    """

    name = "ais"
    description = "Ships (AIS): position, course, speed and name, 162 MHz. Not for navigation"
    default_preset = "ais"
    min_sample_rate = MIN_SAMPLE_RATE
    nmea = True

    def __init__(self, sample_rate: float, center_freq: float = FREQ_HZ) -> None:
        super().__init__(sample_rate)
        self._finder = FrameFinder(sample_rate, center_freq)
        self._group = 0

    def reset(self) -> None:
        self._finder.reset()

    def skip(self, samples: int) -> None:
        self._finder.skip(samples)

    def process(self, iq: ComplexArray) -> list[Detection]:
        return self._read(self._finder.process(iq))

    def flush(self) -> list[Detection]:
        return self._read(self._finder.flush())

    def _read(self, frames: list[Frame]) -> list[Detection]:
        out = []
        for frame in frames:
            message = Message.parse(frame.data)
            if message is not None:
                out.append(self._detection(frame, message))
        return out

    def _detection(self, frame: Frame, m: Message) -> Detection:
        sentences = to_sentences(frame.data, frame.channel, self._group)
        if len(sentences) > 1:
            self._group = (self._group + 1) % 10
        fields: dict[str, Any] = {
            "mmsi": m.id,
            "type": m.type,
            "sender": m.kind,
            "class": m.station,
            "latitude": m.latitude,
            "longitude": m.longitude,
            "speed_kn": m.speed_kn,
            "course": m.course,
            "heading": m.heading,
            "turn": m.turn,
            "turning": m.turning,
            "status": None if m.status is None else STATUS_NAMES[m.status],
            "altitude_m": m.altitude_m,
            "name": m.name,
            "callsign": m.callsign,
            "imo": m.imo,
            "ship_type": None if m.ship_type is None else ship_type_name(m.ship_type),
            "length_m": m.length_m,
            "beam_m": m.beam_m,
            "draught_m": m.draught_m,
            "destination": m.destination,
            "eta": None if m.eta is None else str(m.eta),
            "aid_type": None if m.aid_type is None else AID_TYPES[m.aid_type],
            "virtual": m.virtual,
            "off_position": m.off_position,
            "utc": m.utc,
            "channel": frame.channel,
            "signal_db": frame.signal_db,
            "offset_hz": frame.offset_hz,
            "nmea": sentences,
        }
        time_s = frame.sample_index / self.sample_rate
        return Detection(self.name, frame.sample_index, time_s, _summary(m, fields), fields)


def _summary(m: Message, fields: dict[str, Any]) -> str:
    parts = [m.id, MESSAGE_TYPES.get(m.type, f"message {m.type}")]
    if m.name or m.callsign:
        parts.append(" ".join(filter(None, (m.name, m.callsign and f"({m.callsign})"))))
    parts += [fields[key] for key in ("ship_type", "aid_type") if fields[key]]
    if m.virtual:
        parts.append("virtual")
    if m.off_position:
        parts.append("not in its place")
    if m.latitude is not None:
        parts.append(f"{m.latitude:.4f}, {m.longitude:.4f}")
    elif m.type in (1, 2, 3, 4, 9, 11, 18, 19, 21):
        parts.append("position not available")
    if m.altitude_m is not None:
        parts.append(f"{m.altitude_m} m")
    if m.speed_kn is not None:
        parts.append(f"{m.speed_kn:g} kn")
    if m.course is not None:
        parts.append(f"course {m.course:.0f}°")
    if m.heading is not None:
        parts.append(f"heading {m.heading}°")
    if fields["status"]:
        parts.append(fields["status"])
    if m.length_m:
        parts.append(f"{m.length_m} x {m.beam_m} m")
    if m.draught_m is not None:
        parts.append(f"draught {m.draught_m:g} m")
    if m.destination:
        parts.append(f"to {m.destination}")
    if m.eta:
        parts.append(f"expected {m.eta} UTC")
    if m.utc:
        parts.append(m.utc)
    return "  ".join(parts)
