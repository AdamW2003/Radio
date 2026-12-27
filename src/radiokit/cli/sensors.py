"""What ``radio sensors`` prints."""

from __future__ import annotations

import datetime as dt
import json

from rich.console import Console
from rich.markup import escape

from radiokit.dsp.types import ComplexArray
from radiokit.sensors.bands import BANDS, Band, covers
from radiokit.sensors.message import PSI_PER_BAR, Message, Reading
from radiokit.sensors.receiver import SensorReceiver
from radiokit.sinks.base import Sink
from radiokit.sources.base import SampleSource
from radiokit.sources.file import FileSource

__all__ = ["TYPE_NAMES", "SensorPrinter", "band_of"]

TYPE_NAMES = {
    "tyre": "Tyre",
    "weather": "Weather",
    "home": "Home",
    "energy": "Energy and water",
    "other": "Other",
}


def band_of(source: SampleSource) -> Band:
    """Which band a recording has.

    Raises:
        ValueError: None that is known.
    """
    for band in BANDS.values():
        if covers(band, source.center_freq, source.sample_rate):
            return band
    raise ValueError("it has none of the usual bands. Name its frequency with --freq")


def show_reading(r: Reading) -> str:
    """With its unit, and for tyres also in PSI."""
    if r.unit == "bar":
        return f"{r.value:.2f} bar ({r.value * PSI_PER_BAR:.1f} psi)"
    return f"{r.value:g}{'' if r.unit in ('', '°') else ' '}{r.unit}"


class SensorPrinter(Sink[ComplexArray]):
    """Decodes sensors and prints a line for each message.

    Raises:
        ValueError: The band isn't in what the source receives.
    """

    def __init__(
        self, source: SampleSource, band: Band, console: Console, json_out: bool = False
    ) -> None:
        super().__init__()
        self._console = console
        self._json = json_out
        self._receiver = SensorReceiver(band, source.center_freq, source.sample_rate, retry=False)
        self._rate = source.sample_rate
        self._live = not isinstance(source, FileSource)
        self._position = 0
        self.sensors: set[tuple[str, str | None, str | None]] = set()
        self.messages = 0

    def write(self, block: ComplexArray) -> None:
        self._position += block.size
        self._print(self._receiver.process(block))

    def on_dropped(self, sample_index: int, dropped_samples: int) -> None:
        self._print(self._receiver.skip(dropped_samples))

    def close(self) -> None:
        if self._is_open:
            self._print(self._receiver.finish())
        self._receiver.close()
        super().close()

    def _print(self, messages: list[Message]) -> None:
        for m in messages:
            self.messages += 1
            self.sensors.add(m.key)
            now = dt.datetime.now(dt.UTC)
            # The place in a recording is approximate: rtl_433 answers a little later.
            at = f"{now:%H:%M:%S} UTC" if self._live else f"{self._position / self._rate:7.1f} s"
            if self._json:
                time = now.isoformat(timespec="seconds").replace("+00:00", "Z")
                print(json.dumps(_as_json(m, time if self._live else None)), flush=True)
                continue
            number = " ".join(x for x in (m.id, m.channel and f"channel {m.channel}") if x)
            values = [f"{r.label.lower()} {show_reading(r)}" for r in m.readings.values()]
            values += [label.lower() for label, is_so, _ in m.flags if is_so]
            if m.battery is not None and m.battery <= 0.1:
                values.append("battery low")
            level = "" if m.snr_db is None else f"  {m.snr_db:.0f} dB"
            self._console.print(
                f"{at}  {TYPE_NAMES[m.type]:<8} [bold]{escape(m.model)}[/] {escape(number)}: "
                f"{escape(', '.join(values))}{level}",
                highlight=False,
                soft_wrap=True,
            )


def _as_json(m: Message, time: str | None) -> dict[str, object]:
    return {
        "time": time,
        "type": m.type,
        "model": m.model,
        "id": m.id,
        "channel": m.channel,
        "readings": {r.name: {"value": r.value, "unit": r.unit} for r in m.readings.values()},
        "flags": {label: is_so for label, is_so, _ in m.flags},
        "battery": m.battery,
        "others": m.others,
        "freq_hz": m.freq,
        "signal_db": m.signal_db,
        "snr_db": m.snr_db,
    }
