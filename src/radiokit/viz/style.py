"""Plot styling: one validated palette, recessive axes, single-hue sequential waterfall maps.

* One spectrum trace → one color (no legend needed); detected signals use the second
  categorical slot, always with a text label (the pair is CVD-validated; labels give relief
  for the orange's lower contrast on white).
* The waterfall encodes magnitude, so it uses a single-hue (blue) sequential ramp that
  recedes toward the surface at the noise floor. A rainbow map would invent boundaries that
  aren't in the data.
* Static images are light mode; the live view uses its own dark-mode steps.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from matplotlib.colors import LinearSegmentedColormap

__all__ = ["DARK", "LIGHT", "Theme", "apply_axes_style"]

_BLUE_RAMP = [
    "#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#257de0",
    "#2370cd", "#1b64be", "#1757ac", "#0f4a96", "#0e3d7e",
]  # fmt: skip


@dataclass(frozen=True)
class Theme:
    """Colors for one mode."""

    surface: str
    text: str
    text_secondary: str
    grid: str
    axis: str
    trace: str
    marker: str
    cmap: Any


LIGHT = Theme(
    surface="#ffffff",
    text="#191919",
    text_secondary="#666666",
    grid="#e7e7e7",
    axis="#c2c2c2",
    trace="#257de0",
    marker="#f47230",
    # low power ≈ surface (recedes), high power = dark blue
    cmap=LinearSegmentedColormap.from_list("rk_seq_light", ["#ffffff", *_BLUE_RAMP]),
)

DARK = Theme(
    surface="#191919",
    text="#efefef",
    text_secondary="#9c9c9c",
    grid="#303030",
    axis="#474747",
    trace="#338ced",
    marker="#e76624",
    # low power ≈ dark surface, high power = light blue
    cmap=LinearSegmentedColormap.from_list("rk_seq_dark", ["#191919", *_BLUE_RAMP[::-1]]),
)


def apply_axes_style(ax: Any, theme: Theme) -> None:
    """Recessive grid and axes; text in the theme's inks."""
    ax.set_facecolor(theme.surface)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(theme.axis)
    ax.tick_params(colors=theme.text_secondary, labelsize=9)
    ax.xaxis.label.set_color(theme.text_secondary)
    ax.yaxis.label.set_color(theme.text_secondary)
    ax.title.set_color(theme.text)
    ax.grid(True, color=theme.grid, linewidth=0.6)
    ax.set_axisbelow(True)
