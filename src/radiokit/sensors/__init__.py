"""Wireless sensors: tyre pressure, weather, home, energy. Decoded by rtl_433, a separate program.

* :mod:`~radiokit.sensors.bands` says where they transmit, and cuts such a band out of the samples.
* :mod:`~radiokit.sensors.rtl433` runs rtl_433: samples in, lines of JSON out.
* :mod:`~radiokit.sensors.receiver` joins the two, and starts rtl_433 again if it fails.
* :mod:`~radiokit.sensors.message` checks what it said, and converts units.
* :mod:`~radiokit.sensors.encoder` makes messages, for the simulated radio and tests.

radiokit only receives. Raw codes are thrown away, and remote controls, car keys and alarm systems
aren't decoded, so that nothing here could be used to replay a signal.
"""

from radiokit.sensors.bands import BANDS, Band, custom_band
from radiokit.sensors.message import Message, Reading
from radiokit.sensors.receiver import SensorReceiver
from radiokit.sensors.rtl433 import Rtl433Error

__all__ = [
    "BANDS",
    "Band",
    "Message",
    "Reading",
    "Rtl433Error",
    "SensorReceiver",
    "custom_band",
]
