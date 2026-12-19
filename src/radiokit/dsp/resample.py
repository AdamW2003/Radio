"""Decimation and rational resampling for streams.

**Why decimate before demodulating?** At 2.4 MS/s the dongle sees 2.4 MHz of spectrum, but an
FM broadcast station occupies ~200 kHz and a voice channel ~10 kHz. Low-pass filtering to the
channel bandwidth and then keeping every M-th sample:

* removes adjacent stations and noise *before* the non-linear demodulator mixes them in,
* cuts the CPU cost of everything downstream by M,
* and avoids aliasing, because the filter removes energy above the new Nyquist (fs/2M) first.

:class:`Resampler` implements ``y = downsample_M( h * upsample_L(x) )`` (rate × L/M) with a
polyphase implementation (``scipy.signal.upfirdn``). It is **bit-exact** with a single
``upfirdn(h, x_all, L, M)`` call no matter how the input is split into blocks.
"""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Any

import numpy as np
from scipy import signal

from radiokit.dsp.filters import design_lowpass
from radiokit.dsp.types import AnyArray

__all__ = [
    "Decimator",
    "Resampler",
    "choose_decimation",
    "design_resampler_taps",
    "rational_ratio",
    "resample",
]


def rational_ratio(rate_in: float, rate_out: float, max_denominator: int = 1000) -> Fraction:
    """Return ``L/M`` approximating ``rate_out / rate_in`` (e.g. 2.4 MHz -> 48 kHz = 1/50)."""
    ratio = Fraction(rate_out / rate_in).limit_denominator(max_denominator)
    if ratio <= 0:
        raise ValueError("rates must be positive")
    return ratio


def choose_decimation(rate_in: float, min_rate_out: float) -> int:
    """Largest integer M such that ``rate_in / M >= min_rate_out`` (at least 1)."""
    return max(1, math.floor(rate_in / min_rate_out))


def design_resampler_taps(
    up: int,
    down: int,
    cutoff_hz: float | None = None,
    rate_in: float = 1.0,
    atten_db: float = 60.0,
    transition_frac: float = 0.2,
) -> AnyArray:
    """Design the prototype low-pass for an L/M resampler.

    The filter runs at the intermediate rate ``rate_in·L``. By default it passes up to 80% of the
    lower of the input and output Nyquist frequencies. Pass ``cutoff_hz`` to set a narrower
    bandwidth, e.g. a 5 kHz audio filter.

    Args:
        up: Interpolation factor L.
        down: Decimation factor M.
        cutoff_hz: Pass-band edge in Hz (requires a real ``rate_in``).
        rate_in: Input sample rate in Hz (only meaningful together with ``cutoff_hz``).
        atten_db: Stopband attenuation.
        transition_frac: Transition width as a fraction of the output Nyquist band.
    """
    fs_mid = rate_in * up
    nyq_out = rate_in * up / max(up, down) / 2.0  # min(in, out) Nyquist
    if cutoff_hz is None:
        cutoff_hz = nyq_out * (1.0 - transition_frac / 2.0)
        transition = nyq_out * transition_frac
    else:
        if cutoff_hz >= nyq_out:
            raise ValueError(f"cutoff {cutoff_hz} Hz exceeds the output Nyquist ({nyq_out} Hz)")
        # The stop band may start anywhere below fs_out - cutoff (energy there aliases outside
        # the pass band); the 0.9 margin keeps the -6 dB point strictly below Nyquist.
        transition = min(
            1.8 * (nyq_out - cutoff_hz), max(cutoff_hz * 0.5, nyq_out * transition_frac)
        )
        cutoff_hz = cutoff_hz + transition / 2.0
    max_taps = max(4095, 256 * up + 1)  # polyphase: ~256 taps per branch at most
    return design_lowpass(
        cutoff_hz, fs_mid, transition, atten_db, gain=float(up), max_taps=max_taps
    )


class Resampler:
    """Stateful polyphase rational resampler (rate × ``up/down``).

    The output sample ``k`` lies at position ``k·M`` on the up-sampled grid and depends only on
    inputs up to index ``⌊k·M/L⌋``, so it can be emitted as soon as that input arrives. We
    keep just enough input history (aligned to a multiple of M) to compute the next output with
    ``upfirdn``, which runs in C.

    Args:
        up: Interpolation factor L (>= 1).
        down: Decimation factor M (>= 1).
        taps: Prototype filter at rate ``fs·L``; if omitted one is designed with
            :func:`design_resampler_taps`. Taps may be complex (e.g. for SSB filtering).
    """

    def __init__(self, up: int, down: int, taps: AnyArray | None = None) -> None:
        if up < 1 or down < 1:
            raise ValueError("up and down must be >= 1")
        g = math.gcd(up, down)
        self.up, self.down = up // g, down // g
        self.taps = (
            np.asarray(taps) if taps is not None else design_resampler_taps(self.up, self.down)
        )
        self.reset()

    @classmethod
    def for_rates(
        cls,
        rate_in: float,
        rate_out: float,
        cutoff_hz: float | None = None,
        atten_db: float = 60.0,
        max_denominator: int = 1000,
    ) -> Resampler:
        """Build a resampler converting ``rate_in`` to (approximately) ``rate_out``.

        The achieved output rate is available as :attr:`ratio` × ``rate_in``.
        """
        r = rational_ratio(rate_in, rate_out, max_denominator)
        taps = design_resampler_taps(
            r.numerator, r.denominator, cutoff_hz=cutoff_hz, rate_in=rate_in, atten_db=atten_db
        )
        return cls(r.numerator, r.denominator, taps)

    @property
    def ratio(self) -> Fraction:
        """Output rate / input rate."""
        return Fraction(self.up, self.down)

    @property
    def group_delay_in(self) -> float:
        """Filter delay expressed in *input* samples."""
        return (self.taps.size - 1) / 2.0 / self.up

    def reset(self) -> None:
        """Forget all history; the next block is treated as the start of the stream."""
        self._buf: AnyArray | None = None  # input samples from global index _g0
        self._g0 = 0  # global input index of _buf[0]; always a multiple of `down`
        self._k_next = 0  # global index of the next output sample

    def process(self, x: AnyArray) -> Any:
        """Resample one block. Returns as many outputs as the input so far fully determines."""
        L, M, N = self.up, self.down, self.taps.size
        dtype = np.result_type(x.dtype, self.taps.dtype)
        out_dtype = np.complex64 if np.issubdtype(dtype, np.complexfloating) else np.float32
        x = np.asarray(x, dtype=dtype)
        ext = x if self._buf is None else np.concatenate([self._buf.astype(dtype), x])
        g_end = self._g0 + ext.size  # one past the last global input index available

        # Last output whose newest contributing input (index floor(k*M/L)) has arrived.
        k_last = (g_end * L - 1) // M
        if k_last >= self._k_next:
            y_ext = signal.upfirdn(self.taps, ext, up=L, down=M)
            off = self._g0 * L // M  # output index corresponding to y_ext[0]
            y = y_ext[self._k_next - off : k_last - off + 1]
            self._k_next = k_last + 1
        else:
            y = np.zeros(0, dtype=dtype)

        # Oldest input needed by the next output: ceil((k_next*M - (N-1)) / L).
        i_min = max(0, -(-(self._k_next * M - (N - 1)) // L))
        g0_new = (i_min // M) * M  # aligned so that g0*L is a multiple of M
        g0_new = min(max(g0_new, self._g0), g_end)
        self._buf = ext[g0_new - self._g0 :].copy()
        self._g0 = g0_new
        return np.asarray(y).astype(out_dtype, copy=False)


class Decimator(Resampler):
    """Stateful low-pass + keep-every-M-th-sample decimator.

    Args:
        factor: Decimation factor M.
        taps: Optional custom anti-alias filter (at the input rate).
        cutoff_hz, rate_in: Optional pass-band edge in Hz, given with the input sample rate.
    """

    def __init__(
        self,
        factor: int,
        taps: AnyArray | None = None,
        cutoff_hz: float | None = None,
        rate_in: float = 1.0,
        atten_db: float = 60.0,
    ) -> None:
        if taps is None:
            taps = design_resampler_taps(
                1, factor, cutoff_hz=cutoff_hz, rate_in=rate_in, atten_db=atten_db
            )
        super().__init__(1, factor, taps)
        self.factor = factor


def resample(x: AnyArray, rate_in: float, rate_out: float) -> Any:
    """One-shot (whole-array) resampling with group-delay compensation.

    Convenience wrapper around ``scipy.signal.resample_poly`` for offline analysis. For
    streaming use :class:`Resampler`.
    """
    r = rational_ratio(rate_in, rate_out)
    return signal.resample_poly(x, r.numerator, r.denominator)
