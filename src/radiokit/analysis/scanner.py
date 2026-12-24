"""Band scanner: sweep a frequency range wider than one capture and list the signals in it.

The dongle sees at most ~2.4 MHz at a time, so to survey e.g. 88-108 MHz we step the tuner::

    start                                                               stop
      |<- step ->|<- step ->|<- step ->| ...
           c0         c1         c2           c_k = start + step/2 + k·step

At each center we capture, compute an averaged PSD, and keep only the central ``step`` Hz.
The capture's band edges are attenuated by the RTL2832U's filters, which is why
``step < sample_rate`` (default 80%). The center bins hold the DC spike, so they are
interpolated over. The kept slices are concatenated into one wide spectrum, and signals are
detected against each slice's own noise floor, which tolerates the gain varying across
the band.

The work for one slice is in :func:`scan_slice` and :func:`find_signals`, which the browser
interface uses too, on blocks from a running stream.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import numpy as np

from radiokit.analysis.detection import DetectedSignal, detect_signals, suppress_dc
from radiokit.dsp.spectrum import psd
from radiokit.dsp.types import ComplexArray, Float64Array
from radiokit.sources.base import TunableSource

__all__ = [
    "ScanResult",
    "ScanSlice",
    "find_signals",
    "scan",
    "scan_centers",
    "scan_slice",
    "stitch",
]


@dataclass
class ScanResult:
    """Stitched spectrum and detected signals of a sweep."""

    freqs: Float64Array
    power_db: Float64Array
    noise_floor_db: Float64Array
    signals: list[DetectedSignal]
    centers: list[float]
    rbw_hz: float
    threshold_db: float
    start_hz: float = 0.0
    stop_hz: float = 0.0
    notes: list[str] = field(default_factory=list)


def scan_centers(start: float, stop: float, step: float) -> list[float]:
    """Tuning frequencies covering ``[start, stop]`` in slices of width ``step``."""
    if stop <= start:
        raise ValueError("stop must be greater than start")
    if step <= 0:
        raise ValueError("step must be positive")
    n = int(np.ceil((stop - start) / step - 1e-9))
    return [start + step / 2 + k * step for k in range(n)]


@dataclass(frozen=True)
class ScanSlice:
    """Part of a band: bin frequencies (Hz), their levels, and the noise floor there (dBFS)."""

    freqs: Float64Array
    power_db: Float64Array
    noise_floor_db: Float64Array


def scan_slice(
    x: ComplexArray,
    center: float,
    sample_rate: float,
    low: float,
    high: float,
    *,
    nfft: int,
    overlap: float = 0.0,
    dc_bins: int = 2,
    floor_percentile: float = 50.0,
) -> ScanSlice:
    """The spectrum of one slice, without the DC spike and the edges of the capture.

    Args:
        x: Samples received at ``center``.
        center: Tuning frequency, Hz.
        sample_rate: Samples per second.
        low, high: What to keep, as offsets from ``center`` (Hz).
        nfft: FFT size (resolution = ``sample_rate / nfft``).
        overlap: Overlap of the averaged FFT frames.
        dc_bins: Bins either side of the center to interpolate over.
        floor_percentile: The level that this share of the bins stays below is taken as the
            noise floor. Less than 50 suits bands that are more than half full.
    """
    spec = psd(x, sample_rate, nfft=nfft, overlap=overlap)
    p = suppress_dc(spec.power_db, dc_bins)
    off = spec.offsets
    keep = (off >= low) & (off < high)
    p = p[keep]
    floor = np.median(p) if floor_percentile == 50 else np.percentile(p, floor_percentile)
    return ScanSlice(center + off[keep], p, np.full(p.size, floor))


def stitch(slices: Sequence[ScanSlice], start: float, stop: float) -> ScanSlice:
    """Join adjacent slices and cut the result to ``[start, stop]``."""
    freqs = np.concatenate([s.freqs for s in slices])
    power = np.concatenate([s.power_db for s in slices])
    floor = np.concatenate([s.noise_floor_db for s in slices])
    inside = (freqs >= start) & (freqs <= stop)
    return ScanSlice(freqs[inside], power[inside], floor[inside])


def find_signals(
    part: ScanSlice, *, threshold_db: float, merge_gap_hz: float
) -> list[DetectedSignal]:
    """Signals more than ``threshold_db`` above the noise floor of ``part``."""
    return detect_signals(
        part.freqs,
        part.power_db,
        threshold_db=threshold_db,
        noise_floor_db=part.noise_floor_db,
        merge_gap_hz=merge_gap_hz,
    )


def scan(
    source: TunableSource,
    start: float,
    stop: float,
    step: float | None = None,
    *,
    nfft: int = 1024,
    averages: int = 32,
    threshold_db: float = 10.0,
    merge_gap_hz: float = 25e3,
    dc_bins: int = 2,
    progress: Callable[[int, int, float], None] | None = None,
) -> ScanResult:
    """Sweep ``start``-``stop`` and detect signals.

    Args:
        source: Something that can ``tune()`` and ``capture()`` (RTL-SDR or synthetic).
        start, stop: Range in Hz.
        step: Slice width per tuning step (default 80% of the sample rate; must not exceed
            the sample rate).
        nfft: FFT size per capture (resolution = ``sample_rate / nfft``).
        averages: FFT frames averaged per step (more = smoother floor, slower).
        threshold_db: Detection threshold above the per-slice noise floor.
        merge_gap_hz: Regions closer than this are one signal (wideband signals have dips).
        dc_bins: Bins either side of each center to interpolate over (DC spike).
        progress: Called as ``progress(i, total, center_hz)`` before each step.
    """
    fs = source.sample_rate
    step = step or 0.8 * fs
    if step > fs:
        raise ValueError(f"step ({step / 1e6:g} MHz) cannot exceed the sample rate")
    centers = scan_centers(start, stop, step)
    notes: list[str] = []
    if step > 0.9 * fs:
        notes.append("step > 90% of the sample rate: slice edges include filter roll-off")
    slices: list[ScanSlice] = []
    num_samples = nfft * averages
    for i, fc in enumerate(centers):
        if progress is not None:
            progress(i, len(centers), fc)
        source.tune(fc)
        x = source.capture(num_samples)
        slices.append(scan_slice(x, fc, fs, -step / 2, step / 2, nfft=nfft, dc_bins=dc_bins))
    band = stitch(slices, start, stop)
    signals = find_signals(band, threshold_db=threshold_db, merge_gap_hz=merge_gap_hz)
    return ScanResult(
        band.freqs,
        band.power_db,
        band.noise_floor_db,
        signals,
        centers,
        fs / nfft,
        threshold_db,
        start,
        stop,
        notes,
    )
