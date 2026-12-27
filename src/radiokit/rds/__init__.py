"""RDS: the name, texts and other data that FM stations send along with the sound.

* :mod:`~radiokit.rds.demod` gets the bits out of the signal.
* :mod:`~radiokit.rds.framing` finds groups in them, and tells which blocks are right.
* :mod:`~radiokit.rds.station` puts together what the groups say.
* :mod:`~radiokit.rds.receiver` does these three things one after the other.
* :mod:`~radiokit.rds.text` has the character set and the types of programme.
* :mod:`~radiokit.rds.encoder` makes all of this, for the simulated radio and tests.

Left out on purpose: traffic messages, paging and other data services.
"""

from radiokit.rds.demod import CHANNEL_HZ, MIN_SAMPLE_RATE, BitReceiver
from radiokit.rds.framing import Block, Group, GroupFinder
from radiokit.rds.receiver import RdsReceiver, describe
from radiokit.rds.station import Station
from radiokit.rds.text import region_for

__all__ = [
    "CHANNEL_HZ",
    "MIN_SAMPLE_RATE",
    "BitReceiver",
    "Block",
    "Group",
    "GroupFinder",
    "RdsReceiver",
    "Station",
    "describe",
    "region_for",
]
