"""Live spectrum + waterfall window (matplotlib animation).

**Why matplotlib rather than pyqtgraph?** pyqtgraph is faster, but it needs a Qt binding (a
GUI framework dependency). matplotlib is already a dependency for static plots, and its
TkAgg backend ships with the uv-managed Python builds. With blitting, a 1024-2048 bin
waterfall at 10-20 rows/s is well within its reach, and that is all a live view needs.

Threading: a background thread streams from the source and turns blocks into waterfall rows
(:class:`~radiokit.dsp.WaterfallBuilder`). The GUI thread only pulls finished rows from a
queue and redraws, so slow redraws never stall acquisition. If the GUI falls behind, old rows
are discarded rather than queued without bound.
"""

from __future__ import annotations

import contextlib
import logging
import queue
import threading
from typing import Any

import numpy as np

from radiokit.dsp.spectrum import WaterfallBuilder
from radiokit.sources.base import SampleSource
from radiokit.units import format_freq
from radiokit.viz.style import DARK, Theme, apply_axes_style

__all__ = ["LiveSpectrum"]

log = logging.getLogger(__name__)


class LiveSpectrum:
    """Real-time spectrum and waterfall of a source.

    Args:
        source: Any source (``RtlSdrSource``, or ``FileSource(realtime=True)`` for playback).
        nfft: FFT size.
        rows_per_s: Waterfall rows per second (each row averages the frames in between).
        history_s: Seconds of waterfall to show.
        averaging: Spectrum-trace smoothing factor (0 = none, 0.8 = heavy).
        theme: Color theme (dark by default).
    """

    def __init__(
        self,
        source: SampleSource,
        nfft: int = 2048,
        rows_per_s: float = 15.0,
        history_s: float = 20.0,
        averaging: float = 0.6,
        theme: Theme = DARK,
    ) -> None:
        self.source = source
        self.nfft = nfft
        fs = source.sample_rate
        self.frames_per_row = max(1, round(fs / nfft / rows_per_s))
        self.history = max(10, int(history_s * rows_per_s))
        self.averaging = averaging
        self.theme = theme
        self._rows: queue.Queue[np.ndarray] = queue.Queue(maxsize=self.history)
        self._stop = threading.Event()
        self._error: BaseException | None = None
        self._ended = False

    def _reader(self) -> None:
        wf = WaterfallBuilder(
            self.source.sample_rate,
            self.nfft,
            frames_per_row=self.frames_per_row,
            center_freq=self.source.center_freq,
        )
        block = max(self.nfft * self.frames_per_row, 16_384)
        gen = self.source.stream(block)
        try:
            for x in gen:
                if self._stop.is_set():
                    break
                for row in wf.add(x):
                    with contextlib.suppress(queue.Full):
                        self._rows.put_nowait(row)
        except BaseException as exc:
            self._error = exc
        finally:
            gen.close()
            self._ended = True

    def build(self) -> tuple[Any, Any]:
        """Create the figure; return ``(fig, update)`` where ``update(frame)`` redraws it
        with any rows produced since the last call."""
        import matplotlib.pyplot as plt

        th = self.theme
        fs, fc = self.source.sample_rate, self.source.center_freq
        freqs = (np.fft.fftshift(np.fft.fftfreq(self.nfft, 1 / fs)) + fc) / 1e6
        waterfall = np.full((self.history, self.nfft), np.nan)
        trace = np.full(self.nfft, np.nan)

        fig, (ax1, ax2) = plt.subplots(
            2, 1, figsize=(11, 7), sharex=True, facecolor=th.surface,
            gridspec_kw={"height_ratios": [1, 1.8]}, layout="constrained",
        )  # fmt: skip
        if fig.canvas.manager is not None:
            fig.canvas.manager.set_window_title(f"radiokit live: {format_freq(fc)}")
        for ax in (ax1, ax2):
            apply_axes_style(ax, th)
        (line,) = ax1.plot(freqs, trace, color=th.trace, linewidth=1.2)
        ax1.set_ylabel("Power (dBFS)")
        ax1.set_title(
            f"{format_freq(fc)}  ·  {fs / 1e6:g} MS/s  ·  RBW {fs / self.nfft / 1e3:.2f} kHz",
            loc="left",
            fontsize=11,
        )
        ax1.set_xlim(freqs[0], freqs[-1])
        ax1.set_ylim(-110, 0)
        img = ax2.imshow(
            waterfall, aspect="auto", origin="upper", cmap=th.cmap, interpolation="nearest",
            extent=(freqs[0], freqs[-1], self.history / (fs / self.nfft / self.frames_per_row), 0),
            vmin=-100, vmax=-40,
        )  # fmt: skip
        ax2.grid(False)
        ax2.set_xlabel("Frequency (MHz)")
        ax2.set_ylabel("Seconds ago")
        status = ax1.text(
            0.99, 0.95, "", transform=ax1.transAxes, ha="right", va="top", fontsize=8,
            color=th.text_secondary,
        )  # fmt: skip
        scale = {"n": 0}

        def update(_frame: int) -> tuple[Any, ...]:
            nonlocal trace
            got = 0
            while True:
                try:
                    row = self._rows.get_nowait()
                except queue.Empty:
                    break
                waterfall[1:] = waterfall[:-1]
                waterfall[0] = row
                a = self.averaging
                trace = row if np.isnan(trace).all() else a * trace + (1 - a) * row
                got += 1
            if got:
                line.set_ydata(trace)
                img.set_data(waterfall)
                scale["n"] += got
                if scale["n"] >= 10:  # autoscale color/axes occasionally, not every frame
                    scale["n"] = 0
                    valid = waterfall[~np.isnan(waterfall)]
                    lo, hi = np.percentile(valid, [5, 99.9])
                    img.set_clim(lo, max(hi, lo + 20))
                    t_lo, t_hi = np.nanpercentile(trace, [1, 100])
                    ax1.set_ylim(t_lo - 5, t_hi + 8)
            if self._error is not None:
                status.set_text(f"error: {self._error}")
            elif self._ended:
                status.set_text("stream ended")
            return line, img, status

        return fig, update

    def start_reader(self) -> threading.Thread:
        """Start the background acquisition thread."""
        reader = threading.Thread(target=self._reader, name="live-spectrum", daemon=True)
        reader.start()
        return reader

    def run(self) -> None:
        """Open the window and block until it is closed (or Ctrl+C)."""
        import matplotlib.pyplot as plt
        from matplotlib.animation import FuncAnimation

        fig, update = self.build()
        reader = self.start_reader()
        anim = FuncAnimation(fig, update, interval=50, blit=False, cache_frame_data=False)
        try:
            plt.show()
        except KeyboardInterrupt:
            pass
        finally:
            self._stop.set()
            reader.join(timeout=3.0)
            del anim
            plt.close(fig)
        if self._error is not None and not isinstance(self._error, KeyboardInterrupt):
            raise RuntimeError(f"live view source failed: {self._error}") from self._error
