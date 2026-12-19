"""Visualization: static matplotlib plots and a live spectrum/waterfall window.

matplotlib is imported lazily inside the plotting functions, so importing radiokit never
pulls in a GUI backend.
"""

from radiokit.viz.static import (
    plot_scan,
    plot_spectrum,
    plot_spectrum_and_waterfall,
    plot_waterfall,
    save_or_show,
)

__all__ = [
    "plot_scan",
    "plot_spectrum",
    "plot_spectrum_and_waterfall",
    "plot_waterfall",
    "save_or_show",
]
