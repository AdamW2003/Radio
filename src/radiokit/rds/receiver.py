"""From IQ to what is known about a station: all the steps of RDS put together."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from radiokit.dsp.types import ComplexArray
from radiokit.rds.demod import BitReceiver
from radiokit.rds.framing import Group, GroupFinder
from radiokit.rds.station import Station
from radiokit.rds.text import Region, programme_type

__all__ = ["RdsReceiver", "describe"]


class RdsReceiver:
    """Receives the RDS of one station, from IQ in blocks of any size.

    Attributes:
        station: What is known about it.
        groups: Counts blocks, and knows how good reception is.

    Raises:
        ValueError: 100 kHz to each side of the station aren't within the IQ.
    """

    def __init__(self, sample_rate: float, offset_hz: float = 0.0) -> None:
        self.sample_rate = sample_rate
        self.station = Station()
        self.groups = GroupFinder()
        self._bits = BitReceiver(sample_rate, offset_hz)

    def receive(self, iq: ComplexArray) -> Iterator[Group]:
        """Groups in a block, for those who put them together themselves."""
        return self.groups.process(self._bits.process(iq))

    def process(self, iq: ComplexArray) -> Iterator[float]:
        """Take in a block. Gives the position in the IQ of each group, once it has been read."""
        return self._read(self._bits.process(iq))

    def flush(self) -> Iterator[float]:
        """The stream ends here."""
        return self._read(self._bits.flush())

    def _read(self, bits: list[tuple[int, float]]) -> Iterator[float]:
        for group in self.groups.process(bits):
            self.station.update(group, group.at / self.sample_rate)
            yield group.at

    def skip(self, samples: int) -> None:
        """Samples were lost. What is known about the station stays."""
        self._bits.skip(samples)
        self.groups.reset()

    def reset(self) -> None:
        """Forget everything: a new stream."""
        self._bits.reset()
        self.groups = GroupFinder()
        self.station = Station()


def describe(station: Station, region: Region) -> dict[str, Any]:
    """What is known about a station, ready for JSON. ``None`` where nothing is.

    ``names_from`` tells which list the name of the type of programme is from. The clock is what the
    station says, and often wrong.
    """
    kind = station.programme_type
    return {
        "pi": None if station.pi is None else f"{station.pi:04X}",
        "name": station.name,
        "name_changes": station.name_changes,
        "text": station.text,
        "programme_type": kind,
        "programme_type_name": None if kind is None else programme_type(kind, region),
        "names_from": region,
        "traffic_programme": station.traffic_programme,
        "traffic_announcement": station.traffic_announcement,
        "music": station.music,
        "clock": None if station.clock is None else station.clock.isoformat(timespec="minutes"),
    }
