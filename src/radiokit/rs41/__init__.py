"""Weather balloons: the Vaisala RS41 radiosonde, near 403 MHz.

* :mod:`~radiokit.rs41.demod` finds every sonde in IQ and reads the frames of all at once,
* :mod:`~radiokit.rs41.framing` removes the mask, checks the frames and splits them into blocks,
* :mod:`~radiokit.rs41.reedsolomon` corrects errors in them,
* :mod:`~radiokit.rs41.message` reads what the blocks say,
* :mod:`~radiokit.rs41.calibration` turns measurements into temperature, humidity and pressure,
* :mod:`~radiokit.rs41.geodesy` turns the positions sent into latitude, longitude and height,
* :mod:`~radiokit.rs41.encoder` makes signals, for the simulated radio and tests.

The military RS41-SGM encrypts its data. radiokit shows that such a sonde is there, and doesn't try
to decrypt it.

The format isn't published by the manufacturer. Where the descriptions come from is said in
:mod:`~radiokit.rs41.framing`.
"""

from radiokit.rs41.demod import BAND, MIN_SAMPLE_RATE, SAMPLE_RATE, Frame, FrameFinder, Signal
from radiokit.rs41.message import Reader, Report, read_frame

__all__ = [
    "BAND",
    "MIN_SAMPLE_RATE",
    "SAMPLE_RATE",
    "Frame",
    "FrameFinder",
    "Reader",
    "Report",
    "Signal",
    "read_frame",
]
