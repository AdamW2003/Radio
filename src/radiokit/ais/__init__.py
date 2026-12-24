"""AIS: what ships say about themselves on two channels near 162 MHz.

* :mod:`~radiokit.ais.demod` finds messages in IQ, on both channels at once,
* :mod:`~radiokit.ais.framing` takes them out of the bit stream and checks them,
* :mod:`~radiokit.ais.message` reads their contents,
* :mod:`~radiokit.ais.sentence` writes them as AIVDM sentences for other programs,
* :mod:`~radiokit.ais.encoder` makes messages, for the simulated radio and tests.

This isn't for navigation or for avoiding collisions. Many boats don't send AIS, a receiver
misses messages, and what is sent can be wrong or faked.

Reference: Recommendation ITU-R M.1371-6 (02/2026),
https://www.itu.int/rec/R-REC-M.1371-6-202602-I/en
"""

from radiokit.ais.demod import CHANNELS, FREQ_HZ, SAMPLE_RATE, Frame, FrameFinder
from radiokit.ais.message import Message, ship_type_name
from radiokit.ais.sentence import read_sentences, to_sentences

__all__ = [
    "CHANNELS",
    "FREQ_HZ",
    "SAMPLE_RATE",
    "Frame",
    "FrameFinder",
    "Message",
    "read_sentences",
    "ship_type_name",
    "to_sentences",
]
