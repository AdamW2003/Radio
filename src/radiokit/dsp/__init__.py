"""Pure / explicitly-stateful DSP building blocks.

Stateless functions (``freq_shift``, ``fir_filter``, ``psd`` ...) take and return any state
they need. The matching classes (``Nco``, ``FirFilter``, ``Resampler`` ...) wrap that state for
convenient streaming use: call ``process(block)`` repeatedly and ``reset()`` to start over.
"""

from radiokit.dsp.agc import Agc
from radiokit.dsp.convert import cf32_to_cu8, cu8_to_cf32, from_datatype, to_datatype
from radiokit.dsp.dc import DcBlocker, remove_dc
from radiokit.dsp.filters import (
    FirFilter,
    IirFilter,
    design_bandpass_complex,
    design_lowpass,
    fir_filter,
)
from radiokit.dsp.mixer import Nco, freq_shift
from radiokit.dsp.power import (
    band_power_db,
    clip_fraction,
    estimate_snr_db,
    noise_floor_db,
    power_dbfs,
    snr_db,
)
from radiokit.dsp.resample import (
    Decimator,
    Resampler,
    choose_decimation,
    rational_ratio,
    resample,
)
from radiokit.dsp.spectrum import (
    Spectrogram,
    Spectrum,
    WaterfallBuilder,
    WelchAccumulator,
    psd,
    spectrogram,
)
from radiokit.dsp.squelch import Squelch
from radiokit.dsp.types import ComplexArray, FloatArray
from radiokit.dsp.window import get_window

__all__ = [
    "Agc",
    "ComplexArray",
    "DcBlocker",
    "Decimator",
    "FirFilter",
    "FloatArray",
    "IirFilter",
    "Nco",
    "Resampler",
    "Spectrogram",
    "Spectrum",
    "Squelch",
    "WaterfallBuilder",
    "WelchAccumulator",
    "band_power_db",
    "cf32_to_cu8",
    "choose_decimation",
    "clip_fraction",
    "cu8_to_cf32",
    "design_bandpass_complex",
    "design_lowpass",
    "estimate_snr_db",
    "fir_filter",
    "freq_shift",
    "from_datatype",
    "get_window",
    "noise_floor_db",
    "power_dbfs",
    "psd",
    "rational_ratio",
    "remove_dc",
    "resample",
    "snr_db",
    "spectrogram",
    "to_datatype",
]
