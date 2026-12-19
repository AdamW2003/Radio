"""Window functions for spectral analysis.

An FFT treats each frame as if it repeated forever; the discontinuity at the frame edges smears
energy across all bins (spectral leakage). Tapering the frame with a window trades a wider main
lobe (worse resolution) for much lower sidelobes (better dynamic range).

* ``hann``: good general default (-31 dB first sidelobe).
* ``blackmanharris``: very low sidelobes (-92 dB), for weak signals next to strong ones.
* ``flattop``: accurate amplitude of tones, poor resolution.
* ``boxcar`` (none): best resolution, worst leakage.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
from scipy import signal

from radiokit.dsp.types import FloatArray

__all__ = ["coherent_gain", "enbw_bins", "get_window"]


@lru_cache(maxsize=32)
def _cached_window(name: str, n: int) -> FloatArray:
    w = np.asarray(signal.get_window(name, n, fftbins=True), dtype=np.float32)
    w.setflags(write=False)
    return w


def get_window(name: str, n: int) -> FloatArray:
    """Return a (cached, read-only) periodic window of length ``n`` (``float32``)."""
    return _cached_window(name.lower(), n)


def coherent_gain(w: FloatArray) -> float:
    """Mean of the window: the amplitude scaling a pure tone experiences."""
    return float(np.mean(w))


def enbw_bins(w: FloatArray) -> float:
    """Equivalent noise bandwidth of the window, in FFT bins (Hann = 1.5)."""
    w64 = w.astype(np.float64)
    return float(w64.size * np.sum(w64**2) / np.sum(w64) ** 2)
