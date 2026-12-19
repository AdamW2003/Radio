"""Demodulators: IQ in, audio out. All are stateful and seamless across blocks."""

from __future__ import annotations

from typing import TYPE_CHECKING

from radiokit.demod.am import AmDemod
from radiokit.demod.base import (
    DEMODULATORS,
    Channelizer,
    Demodulator,
    make_demodulator,
    register_demodulator,
)
from radiokit.demod.fm import DeEmphasis, NbfmDemod, QuadratureDemod, WbfmDemod, quadrature_demod
from radiokit.demod.ssb import LsbDemod, UsbDemod

if TYPE_CHECKING:
    from radiokit.config.models import DemodSettings

__all__ = [
    "DEMODULATORS",
    "AmDemod",
    "Channelizer",
    "DeEmphasis",
    "Demodulator",
    "LsbDemod",
    "NbfmDemod",
    "QuadratureDemod",
    "UsbDemod",
    "WbfmDemod",
    "from_settings",
    "make_demodulator",
    "quadrature_demod",
    "register_demodulator",
]


def from_settings(settings: DemodSettings, input_rate: float) -> Demodulator:
    """Build a demodulator from :class:`~radiokit.config.DemodSettings`."""
    return make_demodulator(
        settings.mode,
        input_rate,
        audio_rate=settings.audio_rate,
        offset_hz=settings.offset_hz,
        bandwidth_hz=settings.bandwidth_hz,
        squelch_db=settings.squelch_db,
        deemphasis_us=settings.deemphasis_us,
    )
