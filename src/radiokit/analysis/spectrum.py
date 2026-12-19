"""Spectrum and waterfall computed from any :class:`~radiokit.sources.SampleSource`.

Both stream the source block by block (bounded memory), so they work on long recordings.
"""

from __future__ import annotations

import math

import numpy as np

from radiokit.dsp.power import clip_fraction
from radiokit.dsp.spectrum import Spectrogram, Spectrum, WaterfallBuilder, WelchAccumulator
from radiokit.pipeline import limited_stream
from radiokit.sources.base import SampleSource

__all__ = ["SpectrumReport", "analyze_source"]


class SpectrumReport:
    """Average spectrum + waterfall + clipping statistics of a stretch of signal."""

    def __init__(self, spectrum: Spectrum, waterfall: Spectrogram, clipped: float, samples: int):
        self.spectrum = spectrum
        self.waterfall = waterfall
        #: Fraction of samples at ADC full scale (overload indicator).
        self.clipped_fraction = clipped
        self.samples = samples


def analyze_source(
    source: SampleSource,
    num_samples: int | None = None,
    nfft: int = 2048,
    max_rows: int = 400,
    window: str = "hann",
    block_size: int = 262_144,
) -> SpectrumReport:
    """Compute an averaged PSD and a waterfall from ``source``.

    The waterfall averages enough FFT frames per row that at most ``max_rows`` rows are
    produced (when ``num_samples`` is known), keeping images a sensible size.

    Args:
        source: Any sample source (opened if necessary).
        num_samples: How much signal to analyze (default: until the source ends; required
            for endless sources).
        nfft: FFT size; resolution bandwidth is ``sample_rate / nfft``.
        max_rows: Upper bound on waterfall rows.
        window: Window function.
        block_size: Read size.
    """
    frames = (num_samples or nfft * max_rows) // nfft
    frames_per_row = max(1, math.ceil(frames / max_rows))
    fs, fc = source.sample_rate, source.center_freq
    welch = WelchAccumulator(fs, nfft, window, overlap=0.5, center_freq=fc)
    wf = WaterfallBuilder(fs, nfft, window, frames_per_row, center_freq=fc)
    rows: list[np.ndarray] = []
    clipped = 0.0
    total = 0
    opened = not source.is_open
    if opened:
        source.open()
    try:
        for block in limited_stream(source, block_size, num_samples):
            welch.add(block)
            rows.extend(wf.add(block))
            clipped += clip_fraction(block) * block.size
            total += block.size
    finally:
        if opened:
            source.close()
    if welch.num_averages == 0:
        raise ValueError(f"need at least {nfft} samples for an {nfft}-point spectrum")
    return SpectrumReport(welch.result(), wf.to_spectrogram(rows), clipped / max(total, 1), total)
