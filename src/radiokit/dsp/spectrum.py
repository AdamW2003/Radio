"""Power spectral density, spectrograms and streaming spectrum accumulators.

**Scaling.** With ``scaling="spectrum"`` (the default) a complex exponential of amplitude ``A``
reads ``20·log10(A)`` dBFS at its peak bin, so a full-scale tone is 0 dBFS. That is the
natural reading for "how strong is that carrier". Noise, however, is spread over the bins,
and its per-bin level depends on the FFT size: a noise floor reading falls by 3 dB each time
``nfft`` doubles. Use ``scaling="density"`` (power per Hz) to compare noise levels across
settings.

**Frequency axis.** Complex baseband has unique positive *and* negative frequencies, so the
FFT is ``fftshift``-ed to run from ``-fs/2`` to ``+fs/2``. That axis is then offset by the
center frequency to give absolute RF frequencies.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from radiokit.dsp.types import ComplexArray, Float64Array
from radiokit.dsp.window import enbw_bins, get_window

__all__ = [
    "Spectrogram",
    "Spectrum",
    "WaterfallBuilder",
    "WelchAccumulator",
    "psd",
    "spectrogram",
]

Scaling = Literal["spectrum", "density"]
_EPS = 1e-20


@dataclass(frozen=True)
class Spectrum:
    """An averaged power spectrum.

    Attributes:
        freqs: Absolute bin frequencies in Hz (ascending, length ``nfft``).
        power_db: Power per bin in dB (dBFS for ``scaling="spectrum"``, dBFS/Hz for density).
        sample_rate: Sample rate of the analyzed signal.
        center_freq: RF frequency corresponding to 0 Hz baseband.
        nfft: FFT size.
        enbw_bins: Equivalent noise bandwidth of the window, in bins.
        num_averages: Number of FFT frames averaged.
        scaling: ``"spectrum"`` or ``"density"``.
    """

    freqs: Float64Array
    power_db: Float64Array
    sample_rate: float
    center_freq: float
    nfft: int
    enbw_bins: float
    num_averages: int
    scaling: str = "spectrum"

    @property
    def offsets(self) -> Float64Array:
        """Bin frequencies relative to the center (baseband), in Hz."""
        return self.freqs - self.center_freq

    @property
    def bin_hz(self) -> float:
        """Bin spacing in Hz."""
        return self.sample_rate / self.nfft

    @property
    def power_linear(self) -> Float64Array:
        """Power per bin, linear."""
        out: Float64Array = 10.0 ** (self.power_db / 10.0)
        return out

    def peak(self) -> tuple[float, float]:
        """``(frequency_hz, power_db)`` of the strongest bin."""
        i = int(np.argmax(self.power_db))
        return float(self.freqs[i]), float(self.power_db[i])


@dataclass(frozen=True)
class Spectrogram:
    """A time-frequency power map (waterfall).

    Attributes:
        times: Start time of each row, in seconds from the first sample.
        freqs: Absolute bin frequencies in Hz.
        power_db: Array of shape ``(rows, nfft)``.
    """

    times: Float64Array
    freqs: Float64Array
    power_db: Float64Array
    sample_rate: float
    center_freq: float
    nfft: int


def _scale(w: Float64Array, sample_rate: float, scaling: Scaling) -> float:
    if scaling == "spectrum":
        return float(np.sum(w) ** 2)
    if scaling == "density":
        return float(sample_rate * np.sum(w**2))
    raise ValueError(f"unknown scaling {scaling!r}")


def _frames(x: ComplexArray, nfft: int, hop: int) -> ComplexArray:
    if x.size < nfft:
        x = np.concatenate([x, np.zeros(nfft - x.size, dtype=np.complex64)])
    return sliding_window_view(x, nfft)[::hop]


def _frame_power(frames: ComplexArray, w: Float64Array, batch: int = 1024) -> Float64Array:
    """Sum over frames of ``|FFT(frame·w)|²`` (unshifted), computed in batches to bound memory."""
    acc = np.zeros(frames.shape[1], dtype=np.float64)
    w32 = w.astype(np.float32)
    for i in range(0, frames.shape[0], batch):
        spec = np.fft.fft(frames[i : i + batch] * w32, axis=1)
        acc += np.sum(spec.real.astype(np.float64) ** 2 + spec.imag.astype(np.float64) ** 2, 0)
    return acc


def psd(
    x: ComplexArray,
    sample_rate: float,
    nfft: int = 1024,
    window: str = "hann",
    overlap: float = 0.5,
    center_freq: float = 0.0,
    scaling: Scaling = "spectrum",
) -> Spectrum:
    """Welch-averaged power spectrum of a complex block.

    Averaging ``K`` frames reduces the variance of the noise estimate by ``K`` (the noise floor
    gets "smoother"), without changing the expected level.

    Args:
        x: Complex samples (at least one frame; shorter input is zero-padded).
        sample_rate: Sample rate in Hz.
        nfft: FFT size (frequency resolution is ``sample_rate / nfft``).
        window: Window name (see :mod:`radiokit.dsp.window`).
        overlap: Frame overlap fraction in ``[0, 1)``.
        center_freq: Added to the frequency axis.
        scaling: ``"spectrum"`` (dBFS, tone-calibrated) or ``"density"`` (dBFS/Hz).
    """
    acc = WelchAccumulator(sample_rate, nfft, window, overlap, center_freq, scaling)
    acc.add(np.asarray(x, dtype=np.complex64))
    if acc.num_averages == 0:  # shorter than one frame: zero-pad
        acc.add(np.zeros(nfft - acc._pending.size, dtype=np.complex64))
    return acc.result()


def spectrogram(
    x: ComplexArray,
    sample_rate: float,
    nfft: int = 1024,
    window: str = "hann",
    frames_per_row: int = 1,
    overlap: float = 0.0,
    center_freq: float = 0.0,
    scaling: Scaling = "spectrum",
) -> Spectrogram:
    """Compute a waterfall: each row averages ``frames_per_row`` FFT frames."""
    builder = WaterfallBuilder(
        sample_rate, nfft, window, frames_per_row, overlap, center_freq, scaling
    )
    rows = list(builder.add(np.asarray(x, dtype=np.complex64)))
    return builder.to_spectrogram(rows)


class WelchAccumulator:
    """Streaming Welch PSD: feed blocks with :meth:`add`, read with :meth:`result`.

    Frames straddling block boundaries are handled by keeping the unconsumed tail, so the
    result is identical to :func:`psd` over the concatenated input.
    """

    def __init__(
        self,
        sample_rate: float,
        nfft: int = 1024,
        window: str = "hann",
        overlap: float = 0.5,
        center_freq: float = 0.0,
        scaling: Scaling = "spectrum",
    ) -> None:
        if not 0.0 <= overlap < 1.0:
            raise ValueError("overlap must be in [0, 1)")
        self.sample_rate = sample_rate
        self.nfft = nfft
        self.center_freq = center_freq
        self.scaling: Scaling = scaling
        self.hop = max(1, round(nfft * (1.0 - overlap)))
        self.window = get_window(window, nfft).astype(np.float64)
        self._norm = _scale(self.window, sample_rate, scaling)
        self.reset()

    def reset(self) -> None:
        """Discard accumulated frames."""
        self._acc = np.zeros(self.nfft, dtype=np.float64)
        self.num_averages = 0
        self._pending = np.zeros(0, dtype=np.complex64)

    def add(self, x: ComplexArray) -> None:
        """Accumulate all complete frames in ``x`` (plus any carried-over tail)."""
        buf = np.concatenate([self._pending, x]) if self._pending.size else x
        if buf.size < self.nfft:
            self._pending = buf.copy()
            return
        nframes = (buf.size - self.nfft) // self.hop + 1
        frames = sliding_window_view(buf, self.nfft)[:: self.hop][:nframes]
        self._acc += _frame_power(frames, self.window)
        self.num_averages += nframes
        self._pending = buf[nframes * self.hop :].copy()

    def result(self) -> Spectrum:
        """The average spectrum so far."""
        if self.num_averages == 0:
            raise ValueError("no complete FFT frames accumulated yet")
        p = np.fft.fftshift(self._acc / self.num_averages / self._norm)
        offsets = np.fft.fftshift(np.fft.fftfreq(self.nfft, 1.0 / self.sample_rate))
        return Spectrum(
            freqs=offsets + self.center_freq,
            power_db=10.0 * np.log10(p + _EPS),
            sample_rate=self.sample_rate,
            center_freq=self.center_freq,
            nfft=self.nfft,
            enbw_bins=enbw_bins(self.window.astype(np.float32)),
            num_averages=self.num_averages,
            scaling=self.scaling,
        )


class WaterfallBuilder:
    """Streaming spectrogram: feed blocks, get waterfall rows (dB arrays) as they complete.

    ``max_row_times`` bounds :attr:`row_times` (one entry per row, kept for
    :meth:`to_spectrogram`), for live displays that run indefinitely.
    """

    def __init__(
        self,
        sample_rate: float,
        nfft: int = 1024,
        window: str = "hann",
        frames_per_row: int = 1,
        overlap: float = 0.0,
        center_freq: float = 0.0,
        scaling: Scaling = "spectrum",
        max_row_times: int | None = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.nfft = nfft
        self.max_row_times = max_row_times
        self.frames_per_row = max(1, frames_per_row)
        self.center_freq = center_freq
        self.hop = max(1, round(nfft * (1.0 - overlap)))
        self.window = get_window(window, nfft).astype(np.float64)
        self._norm = _scale(self.window, sample_rate, scaling)
        self._pending = np.zeros(0, dtype=np.complex64)
        self._consumed = 0  # samples consumed before _pending[0]
        self.row_times: list[float] = []

    @property
    def samples_per_row(self) -> int:
        """Input samples advanced per waterfall row."""
        return self.hop * self.frames_per_row

    @property
    def freqs(self) -> Float64Array:
        """Absolute frequency of each column."""
        offsets = np.fft.fftshift(np.fft.fftfreq(self.nfft, 1.0 / self.sample_rate))
        return offsets + self.center_freq

    def discard_pending(self) -> None:
        """Drop the partial row, e.g. at a gap, so no row mixes samples from both sides."""
        self._consumed += self._pending.size
        self._pending = np.zeros(0, dtype=np.complex64)

    def retune(self, center_freq: float) -> None:
        """Continue at a new center frequency; samples from before the change are discarded."""
        self.discard_pending()
        self.center_freq = center_freq

    def add(self, x: ComplexArray) -> Iterator[Float64Array]:
        """Consume a block and yield each completed row (``power_db``, length ``nfft``)."""
        buf = np.concatenate([self._pending, x]) if self._pending.size else x
        need = (self.frames_per_row - 1) * self.hop + self.nfft
        start = 0
        while buf.size - start >= need:
            frames = sliding_window_view(buf[start : start + need], self.nfft)[:: self.hop]
            p = _frame_power(frames[: self.frames_per_row], self.window)
            p = np.fft.fftshift(p / self.frames_per_row / self._norm)
            self.row_times.append((self._consumed + start) / self.sample_rate)
            if self.max_row_times is not None:
                del self.row_times[: max(0, len(self.row_times) - self.max_row_times)]
            yield 10.0 * np.log10(p + _EPS)
            start += self.samples_per_row
        self._consumed += start
        self._pending = buf[start:].copy()

    def to_spectrogram(self, rows: list[Float64Array]) -> Spectrogram:
        """Package rows (as yielded by :meth:`add`) into a :class:`Spectrogram`."""
        data = np.vstack(rows) if rows else np.zeros((0, self.nfft))
        times = np.asarray(self.row_times[-len(rows) :] if rows else [], dtype=np.float64)
        return Spectrogram(times, self.freqs, data, self.sample_rate, self.center_freq, self.nfft)
