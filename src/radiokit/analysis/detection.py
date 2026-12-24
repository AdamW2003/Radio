"""Find signals in a power spectrum: contiguous regions above the noise floor.

A signal is a run of bins more than ``threshold_db`` above the local noise floor. Runs
separated by only a few bins are merged, so the uneven top of an FM station counts as one
signal rather than many. For each region we report the peak bin, its level, its SNR over the
floor, and the occupied bandwidth (the region's width).
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise

import numpy as np
from numpy.typing import NDArray

from radiokit.dsp.spectrum import Spectrum
from radiokit.dsp.types import Float64Array

__all__ = [
    "DetectedSignal",
    "Transmission",
    "detect_signals",
    "find_transmissions",
    "suppress_dc",
]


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


@dataclass(frozen=True)
class Transmission:
    """A signal in a band with channels.

    Attributes:
        freq_hz: Where its power is centered. That is the carrier of AM and, averaged over some
            syllables, also of FM, whose strongest bin can be anywhere in the channel.
        peak_db: Level of its strongest bin.
    """

    freq_hz: float
    peak_db: float


def find_transmissions(
    freqs: Float64Array,
    power_db: Float64Array,
    noise_floor_db: float,
    *,
    threshold_db: float,
    merge_gap_hz: float,
    spacing_hz: float,
) -> list[Transmission]:
    """Detect signals and tell neighbors in a band with channels apart.

    :func:`detect_signals` reports neighboring channels in use at the same time as one wide
    signal, and the outer parts of a strong one as signals of their own. Here, a wide region is cut
    where the power, smoothed over most of a channel, has a dip, and what is closer to something
    stronger than another channel could be is left out.

    Returns:
        Transmissions, strongest first.
    """
    found = detect_signals(
        freqs,
        power_db,
        threshold_db=threshold_db,
        noise_floor_db=noise_floor_db,
        merge_gap_hz=merge_gap_hz,
    )
    if not found:
        return []
    bin_hz = float(np.median(np.diff(freqs)))
    excess = np.maximum(10 ** (power_db / 10) - 10 ** (noise_floor_db / 10), 0.0)
    parts: list[Transmission] = []
    for s in found:
        first, last = (int(i) for i in np.searchsorted(freqs, (s.lower_hz, s.upper_hz)))
        cuts = [first, last]
        if s.bandwidth_hz > 1.5 * spacing_hz:
            cuts[1:1] = (first + _valleys(excess[first:last], spacing_hz / bin_hz)).tolist()
        for a, b in pairwise(cuts):
            weight = excess[a:b]
            center = float(np.sum(freqs[a:b] * weight) / np.sum(weight))
            parts.append(Transmission(center, float(np.max(power_db[a:b]))))
    parts.sort(key=lambda t: -t.peak_db)
    out: list[Transmission] = []
    for t in parts:
        if all(abs(t.freq_hz - other.freq_hz) >= 0.75 * spacing_hz for other in out):
            out.append(t)
    return out


def _valleys(power: Float64Array, spacing: float) -> NDArray[np.intp]:
    """Where to cut a region into transmissions about ``spacing`` bins or more apart."""
    smooth = np.convolve(power, np.ones(max(1, round(0.6 * spacing))), "same")
    padded = np.concatenate([[-np.inf], smooth, [-np.inf]])
    tops = np.flatnonzero((padded[1:-1] >= padded[:-2]) & (padded[1:-1] > padded[2:]))
    chosen: list[int] = []
    for k in tops[np.argsort(-smooth[tops])]:
        # Separate only if there is a dip of 3 dB on the way to every stronger one.
        if all(
            abs(k - c) >= 0.75 * spacing
            and np.min(smooth[min(k, c) : max(k, c) + 1]) <= 0.5 * smooth[k]
            for c in chosen
        ):
            chosen.append(int(k))
    chosen.sort()
    return np.array(
        [a + int(np.argmin(smooth[a : b + 1])) for a, b in pairwise(chosen)],
        dtype=np.intp,
    )
