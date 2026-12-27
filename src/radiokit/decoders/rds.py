"""RDS decoder: name, radio text and type of programme of an FM station.

Receiving and putting together is in :mod:`radiokit.rds`. Each detection has everything that is
known at that moment, and there is a new one whenever something changes.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from radiokit.decoders.base import Decoder, Detection, register_decoder
from radiokit.dsp.types import ComplexArray
from radiokit.rds import MIN_SAMPLE_RATE, RdsReceiver, describe, region_for

__all__ = ["RdsDecoder"]


@register_decoder
class RdsDecoder(Decoder):
    """RDS from one FM station.

    Args:
        sample_rate: IQ sample rate.
        offset_hz: Where the station is, relative to the center of the band.
        deemphasis_us: What is used for listening. With 75 the types of programme have their names
            in North America (RBDS), otherwise those in Europe.
    """

    name = "rds"
    description = "FM radio stations (RDS): name, radio text, type of programme"
    default_preset = "fm_broadcast"
    min_sample_rate = MIN_SAMPLE_RATE

    def __init__(
        self, sample_rate: float, offset_hz: float = 0.0, deemphasis_us: float = 50.0
    ) -> None:
        super().__init__(sample_rate)
        self._region = region_for(deemphasis_us)
        self._receiver = RdsReceiver(sample_rate, offset_hz)
        self._known: dict[str, Any] = {}

    def reset(self) -> None:
        self._receiver.reset()
        self._known = {}

    def skip(self, samples: int) -> None:
        self._receiver.skip(samples)

    def process(self, iq: ComplexArray) -> list[Detection]:
        return self._read(self._receiver.process(iq))

    def flush(self) -> list[Detection]:
        return self._read(self._receiver.flush())

    def _read(self, groups: Iterable[float]) -> list[Detection]:
        out = []
        for at in groups:
            known = describe(self._receiver.station, self._region)
            if known["pi"] is None or known == self._known:
                continue
            self._known = known
            blocks = self._receiver.groups
            fields = known | {
                "blocks": blocks.received,
                "repaired": blocks.repaired,
                "rejected": blocks.rejected,
            }
            out.append(
                Detection(self.name, int(at), at / self.sample_rate, _summary(known), fields)
            )
        return out


def _summary(known: dict[str, Any]) -> str:
    parts = [known["name"] or "(name not known yet)"]
    if known["name_changes"]:
        parts.append("(changes)")
    if known["programme_type_name"]:
        parts.append(known["programme_type_name"])
    if known["text"]:
        parts.append(f'"{known["text"]}"')
    details = [f"PI {known['pi']}"]
    if known["music"] is not None:
        details.append("music" if known["music"] else "speech")
    if known["traffic_programme"]:
        details.append("traffic news now" if known["traffic_announcement"] else "has traffic news")
    if known["clock"]:
        details.append(f"its clock says {known['clock'].replace('T', ' ')}")
    return "  ".join([*parts, f"[{', '.join(details)}]"])
