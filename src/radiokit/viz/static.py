"""Static plots (matplotlib): spectrum, waterfall, combined view, scan results.

Every function takes an optional ``ax``/``fig`` and returns the figure, so plots can be
composed or saved. Use :func:`save_or_show` to write a PNG or open a window.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from radiokit.analysis.detection import DetectedSignal
from radiokit.analysis.scanner import ScanResult
from radiokit.dsp.spectrum import Spectrogram, Spectrum
from radiokit.units import format_freq
from radiokit.viz.style import LIGHT, Theme, apply_axes_style

__all__ = [
    "plot_scan",
    "plot_spectrum",
    "plot_spectrum_and_waterfall",
    "plot_waterfall",
    "save_or_show",
]

_MAX_LABELS = 12


def _new_axes(ax: Any, theme: Theme, figsize: tuple[float, float] = (10, 4)) -> tuple[Any, Any]:
    import matplotlib.pyplot as plt

    if ax is None:
        fig, ax = plt.subplots(figsize=figsize, facecolor=theme.surface)
    else:
        fig = ax.figure
    apply_axes_style(ax, theme)
    return fig, ax


def _mark_signals(ax: Any, signals: Sequence[DetectedSignal], theme: Theme) -> None:
    """Orange markers at signal peaks; label only the strongest few (selective labels)."""
    if not signals:
        return
    ax.scatter(
        [s.freq_hz / 1e6 for s in signals],
        [s.peak_db for s in signals],
        s=64,  # ≥ 8 px markers
        color=theme.marker,
        edgecolors=theme.surface,
        linewidths=2,  # surface ring separates marker from trace
        zorder=5,
    )
    for s in sorted(signals, key=lambda s: s.peak_db, reverse=True)[:_MAX_LABELS]:
        ax.annotate(
            f"{s.freq_hz / 1e6:.3f}",
            (s.freq_hz / 1e6, s.peak_db),
            xytext=(0, 8),
            textcoords="offset points",
            ha="center",
            fontsize=8,
            color=theme.text_secondary,
        )


def plot_spectrum(
    spec: Spectrum,
    ax: Any = None,
    signals: Sequence[DetectedSignal] = (),
    title: str | None = None,
    theme: Theme = LIGHT,
) -> Any:
    """Line plot of an averaged power spectrum (x in MHz)."""
    fig, ax = _new_axes(ax, theme)
    ax.plot(spec.freqs / 1e6, spec.power_db, color=theme.trace, linewidth=1.5)
    _mark_signals(ax, signals, theme)
    unit = "dBFS" if spec.scaling == "spectrum" else "dBFS/Hz"
    ax.set_ylabel(f"Power ({unit})")
    ax.set_xlabel("Frequency (MHz)")
    ax.set_xlim(spec.freqs[0] / 1e6, spec.freqs[-1] / 1e6)
    lo, hi = np.percentile(spec.power_db, [1, 100])
    ax.set_ylim(lo - 5, hi + 8)
    if title:
        ax.set_title(title, loc="left", fontsize=11)
    return fig


def plot_waterfall(
    sg: Spectrogram,
    ax: Any = None,
    vmin: float | None = None,
    vmax: float | None = None,
    theme: Theme = LIGHT,
    colorbar: bool = True,
) -> Any:
    """Waterfall: time runs downward, color = power (single-hue sequential)."""
    fig, ax = _new_axes(ax, theme)
    data = sg.power_db
    if data.size == 0:
        raise ValueError("empty spectrogram")
    if vmin is None:
        vmin = float(np.percentile(data, 30))  # noise floor recedes toward the surface
    if vmax is None:
        vmax = float(np.percentile(data, 99.9))
    t_end = sg.times[-1] + (sg.times[1] - sg.times[0] if sg.times.size > 1 else 0.0)
    im = ax.imshow(
        data,
        aspect="auto",
        origin="upper",
        cmap=theme.cmap,
        vmin=vmin,
        vmax=vmax,
        interpolation="nearest",
        extent=(sg.freqs[0] / 1e6, sg.freqs[-1] / 1e6, t_end, 0.0),
    )
    ax.grid(False)
    ax.set_xlabel("Frequency (MHz)")
    ax.set_ylabel("Time (s)")
    if colorbar:
        cb = fig.colorbar(im, ax=ax, pad=0.01, fraction=0.04)
        cb.set_label("dBFS", color=theme.text_secondary)
        cb.ax.tick_params(colors=theme.text_secondary, labelsize=8)
        cb.outline.set_visible(False)
    return fig


def plot_spectrum_and_waterfall(
    spec: Spectrum,
    sg: Spectrogram,
    signals: Sequence[DetectedSignal] = (),
    title: str | None = None,
    theme: Theme = LIGHT,
) -> Any:
    """PSD on top, waterfall below, sharing the frequency axis."""
    import matplotlib.pyplot as plt

    fig, (ax1, ax2) = plt.subplots(
        2,
        1,
        figsize=(11, 7.5),
        sharex=True,
        gridspec_kw={"height_ratios": [1, 1.6]},
        facecolor=theme.surface,
        layout="constrained",
    )
    plot_spectrum(spec, ax1, signals, title, theme)
    ax1.set_xlabel("")
    plot_waterfall(sg, ax2, theme=theme)
    return fig


def plot_scan(result: ScanResult, title: str | None = None, theme: Theme = LIGHT) -> Any:
    """Stitched sweep spectrum, the detection threshold, and detected signals."""
    fig, ax = _new_axes(None, theme, figsize=(12, 4.5))
    f = result.freqs / 1e6
    ax.plot(f, result.power_db, color=theme.trace, linewidth=1.2)
    thr = result.noise_floor_db + result.threshold_db
    ax.plot(f, thr, color=theme.text_secondary, linewidth=0.8, linestyle=(0, (4, 3)))
    ax.annotate(
        f"floor + {result.threshold_db:g} dB",
        (f[-1], thr[-1]),
        xytext=(-4, 4),
        textcoords="offset points",
        ha="right",
        fontsize=8,
        color=theme.text_secondary,
    )
    _mark_signals(ax, result.signals, theme)
    ax.set_xlim(f[0], f[-1])
    ax.set_xlabel("Frequency (MHz)")
    ax.set_ylabel("Power (dBFS)")
    ax.set_title(
        title
        or f"Scan {format_freq(result.start_hz or result.freqs[0])} – "
        f"{format_freq(result.stop_hz or result.freqs[-1])}, "
        f"RBW {result.rbw_hz / 1e3:.2f} kHz, {len(result.signals)} signal(s)",
        loc="left",
        fontsize=11,
    )
    fig.tight_layout()
    return fig


def save_or_show(fig: Any, path: str | Path | None = None, dpi: int = 120) -> None:
    """Save the figure to ``path`` (format from the extension), or show it interactively."""
    import matplotlib.pyplot as plt

    if path is not None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(path, dpi=dpi, facecolor=fig.get_facecolor())
        plt.close(fig)
    else:
        plt.show()
