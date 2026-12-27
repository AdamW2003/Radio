"""Decoder plugins: IQ in, :class:`Detection` objects out.

Use :func:`available_decoders` to list them and :func:`create_decoder` to instantiate one.
"""

from radiokit.decoders.adsb import AdsbDecoder
from radiokit.decoders.ais import AisDecoder
from radiokit.decoders.base import (
    ENTRY_POINT_GROUP,
    Decoder,
    Detection,
    available_decoders,
    create_decoder,
    get_decoder,
    register_decoder,
)
from radiokit.decoders.ook import OokDecoder
from radiokit.decoders.rs41 import Rs41Decoder
from radiokit.decoders.sstv import SstvDecoder

__all__ = [
    "ENTRY_POINT_GROUP",
    "AdsbDecoder",
    "AisDecoder",
    "Decoder",
    "Detection",
    "OokDecoder",
    "Rs41Decoder",
    "SstvDecoder",
    "available_decoders",
    "create_decoder",
    "get_decoder",
    "register_decoder",
]
