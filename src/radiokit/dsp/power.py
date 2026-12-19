"""Power, noise-floor and SNR estimation.

All levels are in **dBFS**: 0 dBFS is the power of a full-scale complex exponential
(``|x| = 1``). With an 8-bit dongle the usable dynamic range is roughly 45-50 dB in a single
bin before quantization noise dominates. Wider FFTs push the per-bin noise floor lower, but
the total-power range is unchanged.
"""

from __future__ import annotations

import numpy as np

from radiokit.dsp.spectrum import Spectrum, psd
from radiokit.dsp.types import AnyArray, ComplexArray, Float64Array

__all__ = [
    "band_power_db",
    "clip_fraction",
    "estimate_snr_db",
    "noise_floor_db",
    "power_dbfs",
    "snr_db",
]

_EPS = 1e-20


def power_dbfs(x: AnyArray) -> float:
    """Mean power of a block in dBFS: ``10·log10(mean(|x|²))``."""
    if x.size == 0:
        return float("-inf")
    p = np.mean(np.abs(x.astype(np.complex128)) ** 2)
    return float(10.0 * np.log10(p + _EPS))


def clip_fraction(x: ComplexArray, threshold: float = 0.999) -> float:
    """Fraction of samples whose I or Q is at full scale (cu8 byte 0 or 255).

    More than ~0.01% clipped samples means the ADC is overloaded: lower the gain (clipping
    spreads spurious energy across the whole band).
    """
    if x.size == 0:
        return 0.0
    f = np.abs(np.ascontiguousarray(x, dtype=np.complex64).view(np.float32).reshape(-1, 2))
    return float(np.mean(np.max(f, axis=1) >= threshold))


def noise_floor_db(power_db: Float64Array) -> float:
    """Robust per-bin noise-floor estimate: the median bin level.

    The median ignores the few bins occupied by signals as long as they cover less than half
    the band. It reads slightly low on raw (un-averaged) spectra (``ln 2`` ≈ -1.6 dB, because
    a single-frame noise bin is exponentially distributed); with tens of averages the bias is
    negligible.
    """
    return float(np.median(power_db))


def band_power_db(spec: Spectrum, f_lo: float, f_hi: float) -> float:
    """Total power between absolute frequencies ``f_lo`` and ``f_hi`` in dB.

    Bins are summed and divided by the window's equivalent noise bandwidth so that summing
    over the whole band equals the time-domain mean power (Parseval).
    """
    mask = (spec.freqs >= f_lo) & (spec.freqs <= f_hi)
    if not mask.any():
        raise ValueError("no FFT bins inside the requested band")
    total = float(np.sum(spec.power_linear[mask]))
    if spec.scaling == "density":
        total *= spec.bin_hz
    else:
        total /= spec.enbw_bins
    return float(10.0 * np.log10(total + _EPS))


def snr_db(
    spec: Spectrum,
    signal_freq: float,
    signal_bw: float,
    noise_floor: float | None = None,
) -> float:
    """SNR of a signal occupying ``signal_freq ± signal_bw/2`` (absolute Hz).

    ``SNR = (P_band - N_band) / N_band`` where ``N_band`` is the noise floor integrated over the
    same bandwidth. The noise floor defaults to the median bin level.
    """
    lo, hi = signal_freq - signal_bw / 2.0, signal_freq + signal_bw / 2.0
    mask = (spec.freqs >= lo) & (spec.freqs <= hi)
    nbins = int(mask.sum())
    if nbins == 0:
        raise ValueError("signal band contains no FFT bins")
    floor = noise_floor_db(spec.power_db) if noise_floor is None else noise_floor
    total = float(np.sum(spec.power_linear[mask]))
    noise = 10.0 ** (floor / 10.0) * nbins
    sig = max(total - noise, _EPS)
    return float(10.0 * np.log10(sig / noise))


def estimate_snr_db(
    x: ComplexArray,
    sample_rate: float,
    signal_offset_hz: float,
    signal_bw_hz: float,
    nfft: int = 4096,
) -> float:
    """Convenience: SNR of a signal at baseband offset ``signal_offset_hz`` in block ``x``."""
    spec = psd(x, sample_rate, nfft=nfft)
    return snr_db(spec, signal_offset_hz, signal_bw_hz)
