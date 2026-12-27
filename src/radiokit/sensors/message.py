"""What sensors say: rtl_433's output, checked, sorted and in the same units.

All of it comes from strangers' radio signals. So types and lengths are checked, everything else is
left out, and nothing here raises an exception because of what was received.

**Units.** rtl_433 names the unit at the end of a field, and which one it is differs by device:
``temperature_C`` or ``temperature_F``, ``pressure_kPa`` or ``pressure_PSI``. :data:`_UNITS` is the
only place where they are converted. A few fields have no unit in their name and one meaning in
rtl_433's documentation, such as ``humidity`` in percent. Any other field is passed on as it came.

**Raw codes** are left out. They tell nobody anything, and could serve to imitate a device.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

__all__ = ["PSI_PER_BAR", "Message", "Reading", "SensorType", "classify", "parse"]

SensorType = Literal["tyre", "weather", "home", "energy", "other"]

PSI_PER_BAR = 14.503773773

_MAX_TEXT = 64
_MAX_ID = 32
_MAX_FIELDS = 40
_MAX_NUMBER = 1e12


def _times(factor: float) -> Callable[[float], float]:
    return lambda value: value * factor


#: How a field ends, the unit it is converted to, and how. The first that fits counts.
_UNITS: tuple[tuple[str, str, Callable[[float], float]], ...] = (
    ("_mi_h", "km/h", _times(1.609344)),
    ("_km_h", "km/h", _times(1)),
    ("_m_s", "km/h", _times(3.6)),
    ("_mm_h", "mm/h", _times(1)),
    ("_in_h", "mm/h", _times(25.4)),
    ("_ug_m3", "µg/m³", _times(1)),
    ("_inHg", "hPa", _times(33.8638866667)),
    ("_hPa", "hPa", _times(1)),
    ("_kPa", "hPa", _times(10)),
    ("_PSI", "hPa", _times(1000 / PSI_PER_BAR)),
    ("_bar", "hPa", _times(1000)),
    ("_klx", "lx", _times(1000)),
    ("_lux", "lx", _times(1)),
    ("_kWh", "kWh", _times(1)),
    ("_Wh", "kWh", _times(0.001)),
    ("_kW", "W", _times(1000)),
    ("_W", "W", _times(1)),
    ("_VA", "VA", _times(1)),
    ("_mV", "V", _times(0.001)),
    ("_V", "V", _times(1)),
    ("_mA", "A", _times(0.001)),
    ("_A", "A", _times(1)),
    ("_m3", "m³", _times(1)),
    ("_ppm", "ppm", _times(1)),
    ("_ppb", "ppb", _times(1)),
    ("_pct", "%", _times(1)),
    ("_deg", "°", _times(1)),
    ("_km", "km", _times(1)),
    ("_cm", "cm", _times(1)),
    ("_mm", "mm", _times(1)),
    ("_in", "mm", _times(25.4)),
    ("_C", "°C", _times(1)),
    ("_F", "°C", lambda value: (value - 32) / 1.8),
)
#: Fields without a unit in their name whose meaning rtl_433 documents.
_PLAIN = {
    "humidity": "%",
    "humidity_1": "%",
    "humidity_2": "%",
    "moisture": "%",
    "uvi": "",
    "uv_index": "",
    "strike_count": "",
}
#: Something is so or not. The second is whether it is a reason to look.
_FLAGS: dict[str, tuple[str, bool]] = {
    "fast_leak": ("Fast leak", True),
    "pressure_alert": ("Pressure alert", True),
    "temperature_alert": ("Temperature alert", True),
    "leaking": ("Leaking", True),
    "leak_detected": ("Leak detected", True),
    "detect_wet": ("Water detected", True),
    "inflate": ("Being inflated", False),
    "moving": ("Moving", False),
    "is_raining": ("Raining", False),
}
_LABELS = {
    "wind_avg": "Wind",
    "wind_max": "Gusts",
    "wind_dir": "Wind from",
    "rain_rate": "Rain rate",
    "light": "Light",
    "uvi": "UV index",
    "uv_index": "UV index",
    "strike_count": "Lightning strikes",
    "storm_dist": "Storm distance",
    "co2": "CO₂",
    "hcho": "Formaldehyde",
    "pm1": "PM1",
    "pm2_5": "PM2.5",
    "pm4": "PM4",
    "pm10": "PM10",
    "battery": "Battery voltage",
    "supercap": "Capacitor voltage",
}

#: About the signal or the format, and used below or of no interest.
_META = {
    "time", "protocol", "model", "id", "channel", "subtype", "type", "mic", "mod", "freq", "freq1",
    "freq2", "rssi", "snr", "noise", "battery_ok",
}  # fmt: skip
_RAW = re.compile(
    r"(^|_)(raw|codes?|data|payload|encr\w*|key|rolling|sequence|housecode)(_|$)|data$",
    re.IGNORECASE,
)
_HEX = re.compile(r"(0x)?[0-9a-fA-F{}]{17,}")
#: Something measured, though its unit isn't known. Efergy's ``current`` is an example.
_MEASURED = re.compile(r"(temp|humid|moist|press|wind|rain|current|power|energy|depth|water)")
#: Not about the surroundings, so not enough to call something a sensor.
_OWN_STATE = ("battery", "supercap", "charge", "health")

#: Utility meters, if a version of rtl_433 decodes them in spite of having been told not to.
_UTILITY = re.compile(
    r"^(ERT|SCM|IDM|NETIDM|Neptune|Orion|Badger|Wireless-MBus|LandisGyr|MasterMeter|Flowis|Apator)",
    re.IGNORECASE,
)

_ENERGY = {"W", "VA", "kWh", "A", "m³"}
_ENERGY_NAMES = ("current", "power", "energy", "depth")  # (depth: oil and water tanks)
_HOME_MODEL = re.compile(r"BBQ|Meat|Grill|Pool|Fridge|Freezer|Sauna|Thermostat", re.IGNORECASE)


@dataclass(frozen=True)
class Reading:
    """A measured value. ``unit`` can be empty."""

    name: str
    label: str
    value: float
    unit: str


@dataclass(frozen=True)
class Message:
    """What a sensor has sent.

    Attributes:
        id, channel: As sent. Other devices can have the same, and some change with a new battery.
        readings: By name.
        flags: Label, whether it is so, and whether that would be a reason to look.
        battery: 1 is full or good, 0 is low.
        checked: By which checksum rtl_433 knows that it was received as sent, if any.
        others: What isn't understood, as it came.
        freq: Of the signal, in Hz, as measured with the dongle.
        signal_db: Relative to the strongest that can be received.
        snr_db: Relative to the noise.
    """

    model: str
    id: str | None
    channel: str | None
    tyre: bool
    readings: dict[str, Reading]
    flags: tuple[tuple[str, bool, bool], ...] = ()
    battery: float | None = None
    checked: str | None = None
    others: dict[str, str] = field(default_factory=dict)
    freq: float | None = None
    signal_db: float | None = None
    snr_db: float | None = None

    @property
    def key(self) -> tuple[str, str | None, str | None]:
        """What tells sensors apart, as far as that is possible."""
        return self.model, self.id, self.channel

    @property
    def type(self) -> SensorType:
        """What kind of sensor it is."""
        flags = {label for label, _, _ in self.flags}
        return classify(self.model, self.tyre, self.readings.values(), flags, self.others)


def classify(
    model: str,
    tyre: bool,
    readings: Iterable[Reading],
    flags: Iterable[str] = (),
    others: Iterable[str] = (),
) -> SensorType:
    """The kind of sensor, from what it measures. Weather stations send that in several messages."""
    if tyre:
        return "tyre"
    readings = list(readings)
    names = {r.name for r in readings} | set(others)
    if any(r.unit in _ENERGY for r in readings) or any(n.startswith(_ENERGY_NAMES) for n in names):
        return "energy"
    indoors = {"moisture", "co2", "hcho", "setpoint"}
    if (
        _HOME_MODEL.search(model)
        or names & indoors
        or any(name.startswith(("pm", "setpoint")) for name in names)
        or {"Water detected", "Leak detected", "Leaking"} & set(flags)
    ):
        return "home"
    outdoors = (
        "temperature",
        "humidity",
        "wind",
        "rain",
        "light",
        "uv",
        "strike",
        "storm",
        "pressure",
    )
    return "weather" if any(name.startswith(outdoors) for name in names) else "other"


def _text(value: Any, limit: int = _MAX_TEXT) -> str | None:
    """A short text for a text or number. It never contains control characters."""
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        return None
    if isinstance(value, int | float) and _number(value) is None:
        return None
    text = "".join(c for c in str(value) if c.isprintable()).strip()
    return text[:limit] or None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    # (In this order: an int can be too large for a float.)
    return float(value) if abs(value) < _MAX_NUMBER and math.isfinite(value) else None


def _label(name: str) -> str:
    words = name.replace("_", " ").strip()
    return _LABELS.get(name, words[:1].upper() + words[1:])


def _reading(name: str, value: float, tyre: bool) -> Reading | None:
    """A field in our units, or ``None`` if its unit isn't known."""
    if name in _PLAIN:
        return Reading(name, _label(name), value, _PLAIN[name])
    for ending, unit, convert in _UNITS:
        quantity = name.removesuffix(ending)
        if quantity and quantity != name:
            value = convert(value)
            if unit == "hPa" and tyre:
                value, unit = value / 1000, "bar"
            digits = 3 if unit in ("bar", "kWh", "V", "A", "m³") else 2
            return Reading(quantity, _label(quantity), round(value, digits), unit)
    return None


def _refuse(constant: str) -> Any:
    raise ValueError(constant)  # NaN and Infinity


def parse(line: bytes | str) -> Message | None:
    """Read one line of rtl_433's output.

    Returns ``None`` if it isn't a message, or not one of a sensor: something must be measured.
    """
    try:
        fields = json.loads(line, parse_constant=_refuse)
    except (ValueError, RecursionError):
        return None
    if not isinstance(fields, dict):
        return None
    model = _text(fields.get("model"))
    if model is None or not isinstance(fields["model"], str) or _UTILITY.match(model):
        return None
    tyre = fields.get("type") == "TPMS"

    readings: dict[str, Reading] = {}
    flags: list[tuple[str, bool, bool]] = []
    others: dict[str, str] = {}
    for name, value in fields.items():
        if len(readings) + len(flags) + len(others) >= _MAX_FIELDS:
            break
        if name in _META or _RAW.search(name) or not re.fullmatch(r"\w{1,40}", name, re.ASCII):
            continue
        if name in _FLAGS and value in (0, 1):
            label, matters = _FLAGS[name]
            flags.append((label, bool(value), matters))
            continue
        number = _number(value)
        reading = None if number is None else _reading(name, number, tyre)
        if reading is not None:
            readings[reading.name] = reading
        elif (text := _text(value)) is not None and not _HEX.fullmatch(text):
            others[name] = text
    if fields.get("event") == "Water Leak":
        flags.append(("Leak detected", True, True))

    measures = (
        any(not name.startswith(_OWN_STATE) for name in readings)
        or any(matters for _, _, matters in flags)
        or any(_MEASURED.match(name) for name in others)
    )
    if not (tyre or measures):
        return None
    pair = (_number(fields.get("freq1")), _number(fields.get("freq2")))
    freq = _number(fields.get("freq"))
    if pair[0] is not None and pair[1] is not None:
        freq = (pair[0] + pair[1]) / 2
    battery = _number(fields.get("battery_ok"))
    return Message(
        model=model,
        id=_text(fields.get("id"), _MAX_ID),
        channel=_text(fields.get("channel"), _MAX_ID),
        tyre=tyre,
        readings=readings,
        flags=tuple(flags),
        battery=battery if battery is not None and 0 <= battery <= 1 else None,
        checked=_text(fields.get("mic"), 20),
        others=others,
        freq=None if freq is None else round(freq * 1e6),
        signal_db=_number(fields.get("rssi")),
        snr_db=_number(fields.get("snr")),
    )
