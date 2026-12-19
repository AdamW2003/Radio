"""FIR/IIR filter design and stateful streaming filters.

Design uses the Kaiser window method: given a transition width and a stopband attenuation,
``scipy.signal.kaiserord`` picks the number of taps and the window shape. The tap count is
roughly ``(atten_dB - 8) / (2.285 · 2π · transition/fs)``, so narrow transitions at
high sample rates are expensive, which is one reason to decimate early
(see :mod:`radiokit.dsp.resample`).

Streaming filters keep their state explicitly (input history for FIR, ``zi`` for IIR) so that
processing a signal in many small blocks gives the same result as processing it in one.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy import signal

from radiokit.dsp.types import AnyArray, Float64Array

__all__ = [
    "FirFilter",
    "IirFilter",
    "design_bandpass_complex",
    "design_lowpass",
    "fir_filter",
]


def design_lowpass(
    cutoff_hz: float,
    sample_rate: float,
    transition_hz: float | None = None,
    atten_db: float = 60.0,
    gain: float = 1.0,
    max_taps: int = 4095,
) -> Float64Array:
    """Design a linear-phase low-pass FIR with a Kaiser window.

    Args:
        cutoff_hz: -6 dB cutoff frequency (the middle of the transition band).
        sample_rate: Sample rate the filter runs at.
        transition_hz: Transition band width. Defaults to 20% of ``cutoff_hz``.
        atten_db: Desired stopband attenuation in dB.
        gain: DC gain (use ``L`` for an interpolate-by-``L`` filter).
        max_taps: Upper bound on the tap count (the transition widens if this is hit).

    Returns:
        Real filter taps (float64), odd length.
    """
    nyq = sample_rate / 2.0
    if not 0 < cutoff_hz < nyq:
        raise ValueError(f"cutoff {cutoff_hz} Hz must be between 0 and Nyquist ({nyq} Hz)")
    if transition_hz is None:
        transition_hz = 0.2 * cutoff_hz
    transition_hz = min(transition_hz, 2 * min(cutoff_hz, nyq - cutoff_hz))
    numtaps, beta = signal.kaiserord(atten_db, transition_hz / nyq)
    numtaps = min(int(numtaps) | 1, max_taps | 1)  # odd => integer group delay
    taps = signal.firwin(numtaps, cutoff_hz, window=("kaiser", beta), fs=sample_rate)
    return np.asarray(taps, dtype=np.float64) * gain


def design_bandpass_complex(
    low_hz: float,
    high_hz: float,
    sample_rate: float,
    transition_hz: float | None = None,
    atten_db: float = 60.0,
) -> NDArray[np.complex128]:
    """Design a *complex* band-pass FIR passing only ``low_hz..high_hz`` (which may be negative).

    A complex filter can pass positive frequencies and reject the mirror-image negative ones,
    which a real filter cannot. That is the basis of SSB sideband selection.
    It is built by designing a real low-pass of half the bandwidth and shifting it to the band
    center: ``h_bp[n] = h_lp[n] · exp(j·2π·fc·n/fs)``.
    """
    if high_hz <= low_hz:
        raise ValueError("high_hz must be greater than low_hz")
    half_bw = (high_hz - low_hz) / 2.0
    center = (high_hz + low_hz) / 2.0
    lp = design_lowpass(half_bw, sample_rate, transition_hz, atten_db)
    n = np.arange(lp.size) - (lp.size - 1) / 2.0
    return (lp * np.exp(2j * np.pi * center * n / sample_rate)).astype(np.complex128)


def fir_filter(x: AnyArray, taps: AnyArray, history: AnyArray | None = None) -> tuple[Any, Any]:
    """Filter one block with a FIR, carrying ``len(taps) - 1`` samples of history.

    Pure function form of :class:`FirFilter`.

    Returns:
        ``(y, new_history)``; ``y`` has the same length as ``x``.
    """
    taps = np.asarray(taps)
    h = taps.size - 1
    dtype = np.result_type(x.dtype, taps.dtype)
    if history is None:
        history = np.zeros(h, dtype=dtype)
    ext = np.concatenate([history.astype(dtype, copy=False), x.astype(dtype, copy=False)])
    # 'valid' convolution over [history, x] yields exactly len(x) outputs. scipy picks FFT
    # (overlap-add) or direct convolution, whichever is faster for the sizes involved.
    y = signal.convolve(ext, taps, mode="valid")
    new_history = ext[ext.size - h :] if h else ext[:0]
    return y, new_history.copy()


class FirFilter:
    """Stateful FIR filter (no rate change).

    Output dtype is ``complex64`` for complex input and ``float32`` for real input.
    The output is delayed by ``(len(taps) - 1) / 2`` samples (linear-phase group delay).
    """

    def __init__(self, taps: AnyArray) -> None:
        self.taps = np.asarray(taps)
        self._history: AnyArray | None = None

    @property
    def group_delay(self) -> float:
        """Delay in samples introduced by the filter."""
        return (self.taps.size - 1) / 2.0

    def process(self, x: AnyArray) -> Any:
        """Filter one block; history carries over to the next call."""
        y, self._history = fir_filter(x, self.taps, self._history)
        out_dtype = np.complex64 if np.iscomplexobj(y) else np.float32
        return np.asarray(y).astype(out_dtype, copy=False)

    def reset(self) -> None:
        """Clear the filter history."""
        self._history = None


class IirFilter:
    """Stateful IIR filter ``(b, a)`` using ``scipy.signal.lfilter`` with an explicit ``zi``.

    Suitable for low-order filters (DC blockers, de-emphasis, envelope smoothing). For
    high-order designs prefer second-order sections.
    """

    def __init__(self, b: ArrayLike, a: ArrayLike) -> None:
        self.b = np.atleast_1d(np.asarray(b, dtype=np.float64))
        self.a = np.atleast_1d(np.asarray(a, dtype=np.float64))
        self._zi: AnyArray | None = None

    def process(self, x: AnyArray) -> Any:
        """Filter one block; ``zi`` carries over to the next call."""
        if self._zi is None:
            n = max(self.a.size, self.b.size) - 1
            self._zi = np.zeros(n, dtype=np.result_type(x.dtype, np.float64))
        elif np.iscomplexobj(x) and not np.iscomplexobj(self._zi):
            self._zi = self._zi.astype(np.complex128)
        y, self._zi = signal.lfilter(self.b, self.a, x, zi=self._zi)
        out_dtype = np.complex64 if np.iscomplexobj(y) else np.float32
        return np.asarray(y).astype(out_dtype, copy=False)

    def reset(self) -> None:
        """Clear the filter state."""
        self._zi = None
