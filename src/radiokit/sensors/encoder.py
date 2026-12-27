"""Messages of two kinds of sensors, for the simulated radio and tests.

**Thermometer (Nexus).** Sold under many names. A message has 36 bits: 8 for a random number, one
that the battery is good, a zero, 2 for the channel, 12 for the temperature in tenths of a degree,
four ones, and 8 for the humidity. It has no checksum. Each bit is a pulse of 0.5 ms and a pause:
1 ms for 0 and 2 ms for 1. A pause of 4 ms follows, and all of it is repeated. Described at
https://github.com/Binky7/nexus433 and by others.

**Tyre pressure (Ford).** 8 bytes: 4 for the number of the sensor, the pressure in quarters of a
PSI, the temperature plus 56 °C, flags, and the sum of the others. Each bit becomes two, 52 µs long:
10 for 1, 01 for 0 (Manchester code). They are sent by shifting the frequency (FSK), after a
beginning by which receivers recognize it. The facts come from what rtl_433 says about its decoder;
this is not its code.
"""

from __future__ import annotations

from radiokit.sensors.message import PSI_PER_BAR

__all__ = ["TYRE_BIT_S", "thermometer_pulses", "tyre_bits"]

#: Length of half a bit of a tyre sensor.
TYRE_BIT_S = 52e-6

_PULSE_S = 0.5e-3
_PAUSES_S = {"0": 1e-3, "1": 2e-3}
_END_S = 4e-3
_BEGINNING = "0101010101010110"


def thermometer_pulses(
    number: int,
    temperature_c: float,
    humidity: int,
    channel: int = 1,
    battery_ok: bool = True,
    repeats: int = 10,
) -> list[tuple[float, float]]:
    """When the transmitter is on: (from, to) in seconds since the beginning."""
    if not (0 <= number < 256 and 1 <= channel <= 3 and 0 <= humidity <= 100):
        raise ValueError("number, channel or humidity can't be sent")
    tenths = round(temperature_c * 10) & 0xFFF
    bits = f"{number:08b}{battery_ok:d}0{channel - 1:02b}{tenths:012b}1111{humidity:08b}"
    pulses = []
    at = 0.0
    for _ in range(repeats):
        for pause in (*(_PAUSES_S[bit] for bit in bits), _END_S):
            pulses.append((at, at + _PULSE_S))
            at += _PULSE_S + pause
    return pulses


def tyre_bits(number: int, pressure_bar: float, temperature_c: int, flags: int = 0x46) -> str:
    """What a tyre sensor sends, as ones and zeros of :data:`TYRE_BIT_S` each."""
    quarters = round(pressure_bar * PSI_PER_BAR * 4)
    if not (0 <= quarters < 256 and -56 <= temperature_c < 72):
        raise ValueError("pressure or temperature can't be sent")
    data = [*number.to_bytes(4, "big"), quarters, temperature_c + 56, flags]
    data.append(sum(data) & 0xFF)
    bits = "".join(f"{byte:08b}" for byte in data)
    return _BEGINNING + "".join("10" if bit == "1" else "01" for bit in bits)
