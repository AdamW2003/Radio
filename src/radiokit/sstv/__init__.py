"""Slow-scan television: mode definitions, a receiver for audio, and an encoder for tests.

:class:`~radiokit.decoders.sstv.SstvDecoder` makes the receiver a decoder plugin for IQ.
"""

from radiokit.sstv.encoder import color_card, encode_audio, fit_image
from radiokit.sstv.modes import MODES, SstvMode, find_mode
from radiokit.sstv.receiver import SstvImage, SstvReceiver

__all__ = [
    "MODES",
    "SstvImage",
    "SstvMode",
    "SstvReceiver",
    "color_card",
    "encode_audio",
    "find_mode",
    "fit_image",
]
