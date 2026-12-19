"""radiokit: a foundation for building RTL-SDR (Blog V3) receivers in Python.

Pipeline: **source → processing → sink**. Hardware is just one interchangeable source:

* :mod:`radiokit.sources`: ``RtlSdrSource``, ``FileSource``, ``SyntheticSource``
* :mod:`radiokit.dsp`: pure / explicitly stateful DSP blocks
* :mod:`radiokit.demod`: WBFM, NBFM, AM, USB/LSB
* :mod:`radiokit.decoders`: plugin decoders (example: OOK pulse decoder)
* :mod:`radiokit.sinks`: SigMF/raw recorders, audio, WAV
* :mod:`radiokit.analysis`: spectrum, waterfall, band scanner, signal detection
"""

__version__ = "0.1.0"
