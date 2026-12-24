"""ADS-B: what aircraft say about themselves on 1090 MHz.

* :mod:`~radiokit.adsb.demod` finds messages in IQ and checks them (2 MS/s),
* :mod:`~radiokit.adsb.message` reads their contents,
* :mod:`~radiokit.adsb.cpr` works out positions, which are sent in two halves,
* :mod:`~radiokit.adsb.encoder` makes messages, for the simulated radio and tests.

Reference: ICAO Doc 9871 and RTCA DO-260B, as explained in J. Sun, "The 1090 Megahertz Riddle"
(https://mode-s.org/1090mhz/).
"""

from radiokit.adsb.demod import FREQ_HZ, SAMPLE_RATE, Frame, MessageFinder, crc24
from radiokit.adsb.message import Message, parse_message

__all__ = [
    "FREQ_HZ",
    "SAMPLE_RATE",
    "Frame",
    "Message",
    "MessageFinder",
    "crc24",
    "parse_message",
]
