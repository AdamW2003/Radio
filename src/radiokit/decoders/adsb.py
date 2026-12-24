"""ADS-B decoder: identity, position and speed of aircraft, from 1090 MHz at 2 MS/s.

Finding and reading messages is in :mod:`radiokit.adsb`. This adds what needs memory: a position
takes two messages, or one and the last position.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from radiokit.adsb.cpr import Cpr, decode_near, decode_pair, decode_surface_pair, distance_km
from radiokit.adsb.demod import SAMPLE_RATE, Frame, MessageFinder
from radiokit.adsb.message import Message, parse_message
from radiokit.decoders.base import Decoder, Detection, register_decoder
from radiokit.dsp.types import ComplexArray

__all__ = ["AdsbDecoder"]

#: An even and an odd message may be this far apart to be decoded together.
_PAIR_S = 10.0
#: An aircraft that hasn't been heard for this long starts anew.
_FORGET_S = 60.0
#: Aircraft remembered at once. The one silent for longest is forgotten first.
_MAX_AIRCRAFT = 1000
#: Farther than this in the time since the last position is impossible: 1 km for inaccuracy, plus
#: 0.7 km/s, or 1360 kt.
_SLACK_KM = 1.0
_MAX_KM_PER_S = 0.7
#: After this many impossible positions in a row, the one they are compared with must be wrong.
_MAX_REJECTED = 3
#: Aircraft on the ground are only heard from nearby. (Their messages repeat every 90 degrees.)
_SURFACE_KM = 80.0
#: What is passed on as it is in the message.
_EXTRA = (
    "category",
    "gnss_minus_baro_ft",
    "squawk",
    "emergency",
    "selected_altitude_ft",
    "selected_by",
    "selected_heading_deg",
    "pressure_hpa",
    "modes",
    "adsb_version",
    "accuracy_m",
)


@dataclass
class _Track:
    """What is remembered of one aircraft to decode its next position. Times in seconds."""

    heard: float
    pair: dict[bool, tuple[float, Cpr]] = field(default_factory=dict)
    position: tuple[float, float] | None = None
    position_time: float = 0.0
    rejected: int = 0


@register_decoder
class AdsbDecoder(Decoder):
    """ADS-B messages from aircraft (1090 MHz in the center, 2 MS/s).

    Args:
        sample_rate: IQ sample rate; only 2 MS/s works.
        latitude: Where the antenna is, degrees north. Only used to decode positions of
            aircraft on the ground, which are ambiguous without it.
        longitude: The same, degrees east.
    """

    name = "adsb"
    description = "Aircraft (ADS-B): callsign, position, altitude and speed, 1090 MHz at 2 MS/s"
    default_preset = "adsb_1090"
    min_sample_rate = SAMPLE_RATE

    def __init__(
        self, sample_rate: float, latitude: float | None = None, longitude: float | None = None
    ) -> None:
        if abs(sample_rate - SAMPLE_RATE) > 1:
            raise ValueError(f"decoder 'adsb' needs exactly 2 MS/s, got {sample_rate / 1e6:g} MS/s")
        super().__init__(sample_rate)
        #: ``(latitude, longitude)`` of the antenna. May be changed at any time.
        self.location: tuple[float, float] | None = None
        if latitude is not None and longitude is not None:
            if not (abs(latitude) <= 90 and abs(longitude) <= 180):
                raise ValueError("latitude goes from -90 to 90 and longitude from -180 to 180")
            self.location = (latitude, longitude)
        elif latitude is not None or longitude is not None:
            raise ValueError("give both latitude and longitude, or neither")
        self._finder = MessageFinder()
        self._tracks: dict[str, _Track] = {}

    def reset(self) -> None:
        self._finder.reset()
        self._tracks.clear()

    def skip(self, samples: int) -> None:
        self._finder.skip(samples)

    def process(self, iq: ComplexArray) -> list[Detection]:
        return self._read(self._finder.process(iq))

    def flush(self) -> list[Detection]:
        return self._read(self._finder.flush())

    def _read(self, frames: list[Frame]) -> list[Detection]:
        out = []
        for frame in frames:
            message = parse_message(frame.data)
            if message is not None:
                out.append(self._detection(frame, message))
        return out

    def _detection(self, frame: Frame, m: Message) -> Detection:
        time_s = frame.sample_index / self.sample_rate
        track = self._track(m.icao, time_s)
        position = self._locate(track, m.cpr, time_s) if m.cpr else None
        fields = {
            "icao": m.icao,
            "type": m.kind,
            "callsign": m.callsign,
            "latitude": position and round(position[0], 5),
            "longitude": position and round(position[1], 5),
            "altitude_ft": m.altitude_ft,
            "speed_kt": m.speed_kt,
            "speed_type": m.speed_type,
            "track_deg": m.track_deg,
            "track_type": m.track_type,
            "vertical_rate_fpm": m.vertical_rate_fpm,
            **{name: getattr(m, name) for name in _EXTRA},
            "signal_db": frame.signal_db,
            "raw": frame.data.hex().upper(),
        }
        return Detection(self.name, frame.sample_index, time_s, _summary(m, position), fields)

    def _track(self, icao: str, now: float) -> _Track:
        # Kept in the order in which they were last heard.
        track = self._tracks.pop(icao, None)
        if track is None or now - track.heard > _FORGET_S:
            track = _Track(now)
        track.heard = now
        self._tracks[icao] = track
        if len(self._tracks) > _MAX_AIRCRAFT:
            del self._tracks[next(iter(self._tracks))]
        return track

    def _locate(self, track: _Track, cpr: Cpr, now: float) -> tuple[float, float] | None:
        if cpr.surface and self.location is None:
            return None
        other = track.pair.get(not cpr.odd)
        track.pair[cpr.odd] = (now, cpr)
        if now - track.position_time > _FORGET_S:
            track.position = None  # it may have crossed into another zone since
        if track.position is not None:
            position = decode_near(cpr, track.position)
            limit = _SLACK_KM + _MAX_KM_PER_S * (now - track.position_time)
            if position is None or distance_km(track.position, position) > limit:
                track.rejected += 1
                if track.rejected >= _MAX_REJECTED:
                    track.position = None
                    track.pair = {cpr.odd: (now, cpr)}
                return None
        else:
            if other is None or now - other[0] > _PAIR_S or other[1].surface != cpr.surface:
                return None
            even, odd = (other[1], cpr) if cpr.odd else (cpr, other[1])
            if not cpr.surface:
                position = decode_pair(even, odd, cpr.odd)
            else:
                assert self.location is not None
                position = decode_surface_pair(even, odd, cpr.odd, self.location, _SURFACE_KM)
            if position is None:
                return None
        track.position, track.position_time, track.rejected = position, now, 0
        return position


def _summary(m: Message, position: tuple[float, float] | None) -> str:
    parts = [f"{m.icao:7}"]
    if m.kind == "identification":
        parts.append(f"callsign {m.callsign or 'unreadable'}")
    if m.cpr is not None:
        parts.append(
            f"position {position[0]:.4f}, {position[1]:.4f}"
            if position
            else "position not known yet"
        )
        if m.cpr.surface:
            parts.append("on the ground")
    if m.altitude_ft is not None:
        parts.append(f"{m.altitude_ft} ft")
    if m.speed_kt is not None:
        name = "" if m.speed_type == "ground" else f" {m.speed_type} airspeed"
        parts.append(f"{m.speed_kt:g} kt{name}")
    if m.track_deg is not None:
        parts.append(f"{m.track_type} {m.track_deg:.0f}°")
    if m.vertical_rate_fpm is not None:
        parts.append(f"{m.vertical_rate_fpm:+d} ft/min")
    if m.squawk is not None:
        parts.append(f"squawk {m.squawk}")
    if m.emergency not in (None, "none"):
        parts.append(f"EMERGENCY: {m.emergency}")
    if m.kind == "autopilot":
        parts.append("autopilot set to")
        if m.selected_altitude_ft is not None:
            parts.append(f"{m.selected_altitude_ft} ft")
        if m.selected_heading_deg is not None:
            parts.append(f"heading {m.selected_heading_deg:.0f}°")
        if m.pressure_hpa is not None:
            parts.append(f"{m.pressure_hpa:g} hPa")
    if m.adsb_version is not None:
        parts.append(f"ADS-B version {m.adsb_version}")
    return "  ".join(parts)
