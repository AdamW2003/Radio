"""Find signals in a power spectrum: contiguous regions above the noise floor.

A signal is a run of bins more than ``threshold_db`` above the local noise floor. Runs
separated by only a few bins are merged, so the uneven top of an FM station counts as one
signal rather than many. For each region we report the peak bin, its level, its SNR over the
floor, and the occupied bandwidth (the region's width).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from radiokit.dsp.spectrum import Spectrum
from radiokit.dsp.types import Float64Array

__all__ = ["DetectedSignal", "detect_signals", "suppress_dc"]


@dataclass(frozen=True)
class DetectedSignal:
    """A detected signal.

    Attributes:
        freq_hz: Frequency of the strongest bin.
        peak_db: Level of that bin.
        snr_db: Peak level above the local noise floor.
        lower_hz, upper_hz: Edges of the region above threshold.
    """

    freq_hz: float
    peak_db: float
    snr_db: float
    lower_hz: float
    upper_hz: float

    @property
    def center_hz(self) -> float:
        """Middle of the occupied region: a better carrier estimate than the peak bin for
        wideband signals (an FM station's strongest bin can sit anywhere within ±75 kHz)."""
        return (self.lower_hz + self.upper_hz) / 2.0

    @property
    def bandwidth_hz(self) -> float:
        """Occupied bandwidth (region width)."""
        return self.upper_hz - self.lower_hz


def suppress_dc(power_db: Float64Array, bins: int = 2) -> Float64Array:
    """Replace the ``±bins`` around the center bin by a linear interpolation of its neighbours.

    Removes the RTL-SDR DC spike from a (fftshift-ed) single-capture spectrum, so it is not
    reported as a signal. Returns a copy.
    """
    out = power_db.copy()
    if bins <= 0:
        return out
    c = power_db.size // 2
    lo, hi = c - bins, c + bins
    if lo < 1 or hi >= power_db.size - 1:
        return out
    out[lo : hi + 1] = np.linspace(power_db[lo - 1], power_db[hi + 1], hi - lo + 3)[1:-1]
    return out


def detect_signals(
    freqs: Float64Array | Spectrum,
    power_db: Float64Array | None = None,
    *,
    threshold_db: float = 10.0,
    noise_floor_db: float | Float64Array | None = None,
    merge_gap_hz: float | None = None,
    min_bandwidth_hz: float = 0.0,
) -> list[DetectedSignal]:
    """Detect signals as regions above ``noise floor + threshold_db``.

    Args:
        freqs: Bin frequencies (Hz), or a :class:`~radiokit.dsp.Spectrum`.
        power_db: Bin levels (omit when passing a Spectrum).
        threshold_db: Minimum height above the floor.
        noise_floor_db: Scalar or per-bin floor (default: median of ``power_db``).
        merge_gap_hz: Merge regions separated by less than this (default: 4 bins).
        min_bandwidth_hz: Discard narrower regions.

    Returns:
        Signals sorted by frequency.
    """
    if isinstance(freqs, Spectrum):
        power_db = freqs.power_db
        freqs = freqs.freqs
    if power_db is None:
        raise ValueError("power_db is required")
    f = np.asarray(freqs, dtype=np.float64)
    p = np.asarray(power_db, dtype=np.float64)
    if f.size < 2:
        return []
    floor = (
        np.full_like(p, np.median(p))
        if noise_floor_db is None
        else np.broadcast_to(np.asarray(noise_floor_db, dtype=np.float64), p.shape)
    )
    bin_hz = float(np.median(np.diff(f)))
    gap_bins = max(1, round((merge_gap_hz if merge_gap_hz is not None else 4 * bin_hz) / bin_hz))

    above = p > floor + threshold_db
    idx = np.flatnonzero(above)
    if idx.size == 0:
        return []
    # Split into runs wherever consecutive above-threshold bins are > gap_bins apart.
    breaks = np.flatnonzero(np.diff(idx) > gap_bins)
    starts = np.concatenate([[idx[0]], idx[breaks + 1]])
    ends = np.concatenate([idx[breaks], [idx[-1]]])

    out: list[DetectedSignal] = []
    for s, e in zip(starts, ends, strict=True):
        k = s + int(np.argmax(p[s : e + 1]))
        lower = f[s] - bin_hz / 2
        upper = f[e] + bin_hz / 2
        if upper - lower < min_bandwidth_hz:
            continue
        out.append(
            DetectedSignal(
                freq_hz=float(f[k]),
                peak_db=float(p[k]),
                snr_db=float(p[k] - floor[k]),
                lower_hz=float(lower),
                upper_hz=float(upper),
            )
        )
    return out
