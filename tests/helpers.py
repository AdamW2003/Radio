"""Test helpers: known-answer signals and chunked processing."""

from __future__ import annotations

import numpy as np


def tone(freq: float, fs: float, n: int, amp: float = 1.0, phase: float = 0.0) -> np.ndarray:
    """Complex exponential test tone (complex64)."""
    t = np.arange(n) / fs
    return (amp * np.exp(1j * (2 * np.pi * freq * t + phase))).astype(np.complex64)


def dominant_freq(x: np.ndarray, fs: float) -> float:
    """Frequency (Hz) of the strongest component of a real or complex signal."""
    w = np.hanning(x.size)
    if np.iscomplexobj(x):
        spec = np.abs(np.fft.fft(x * w))
        freqs = np.fft.fftfreq(x.size, 1 / fs)
    else:
        spec = np.abs(np.fft.rfft(x * w))
        freqs = np.fft.rfftfreq(x.size, 1 / fs)
    return float(freqs[int(np.argmax(spec))])


def process_in_chunks(proc, x: np.ndarray, sizes: list[int] | None = None, seed: int = 0):
    """Feed ``x`` through ``proc`` (callable) in random-sized chunks and concatenate outputs."""
    r = np.random.default_rng(seed)
    out = []
    i = 0
    k = 0
    while i < x.size:
        n = sizes[k % len(sizes)] if sizes else int(r.integers(1, 5000))
        out.append(proc(x[i : i + n]))
        i += n
        k += 1
    return np.concatenate(out)
