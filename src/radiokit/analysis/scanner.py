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
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from radiokit.analysis.detection import DetectedSignal, detect_signals, suppress_dc
from radiokit.dsp.spectrum import psd
from radiokit.dsp.types import Float64Array
from radiokit.sources.base import TunableSource

__all__ = ["ScanResult", "scan", "scan_centers"]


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
    f_parts: list[Float64Array] = []
    p_parts: list[Float64Array] = []
    floor_parts: list[Float64Array] = []
    num_samples = nfft * averages
    for i, fc in enumerate(centers):
        if progress is not None:
            progress(i, len(centers), fc)
        source.tune(fc)
        x = source.capture(num_samples)
        spec = psd(x, fs, nfft=nfft, overlap=0.0)
        p = suppress_dc(spec.power_db, dc_bins)
        off = spec.offsets
        keep = (off >= -step / 2) & (off < step / 2)
        f_parts.append(fc + off[keep])
        p_parts.append(p[keep])
        floor_parts.append(np.full(int(keep.sum()), np.median(p[keep])))
    freqs = np.concatenate(f_parts)
    power = np.concatenate(p_parts)
    floor = np.concatenate(floor_parts)
    inside = (freqs >= start) & (freqs <= stop)
    freqs, power, floor = freqs[inside], power[inside], floor[inside]
    signals = detect_signals(
        freqs, power, threshold_db=threshold_db, noise_floor_db=floor, merge_gap_hz=merge_gap_hz
    )
    return ScanResult(
        freqs, power, floor, signals, centers, fs / nfft, threshold_db, start, stop, notes
    )
