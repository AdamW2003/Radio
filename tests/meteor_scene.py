"""What a weather satellite would see: land, sea and clouds, drawn from the map of the browser.

Only a simulation. The coastlines are real, so it can be checked whether images end up in the right
place, but a real image is harder: coasts are fainter and clouds larger.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

from radiokit.server.swath import WIDTH, Swath

COAST = Path(__file__).parents[1] / "frontend" / "src" / "assets" / "map-fine.json"
_PER_DEGREE = 40


@cache
def _land() -> Any:
    """Land and sea by longitude and latitude, 40 points per degree."""
    data = json.loads(COAST.read_text())
    lines = [np.cumsum(np.reshape(line, (-1, 2)), axis=0) for line in data["coast"]]
    rings, pieces = [], []
    for line in lines:
        (rings if abs(line[0] - line[-1]).max() <= 2 else pieces).append(line)
    while pieces:  # continents come in several
        ring = pieces.pop()
        while True:
            gaps = [abs(p[0] - ring[-1]).max() for p in pieces]
            if not gaps or min(gaps) > 5:
                break
            ring = np.concatenate([ring, pieces.pop(int(np.argmin(gaps)))])
        rings.append(ring)
    image = Image.new("L", (360 * _PER_DEGREE, 180 * _PER_DEGREE))
    draw = ImageDraw.Draw(image)
    for ring in rings:
        x = (ring[:, 0] / data["scale"] + 180) * _PER_DEGREE
        y = (90 - ring[:, 1] / data["scale"]) * _PER_DEGREE
        if len(ring) > 2:
            draw.polygon(list(zip(x.tolist(), y.tolist(), strict=True)), fill=1)
    return np.asarray(image, bool)


def render(swath: Swath, *, clouds: float = 0.3, coasts: bool = True) -> Any:
    """An image as seen by the instrument. ``clouds`` is the part of the sky that they cover."""
    latitude, longitude = swath.ground(np.arange(WIDTH)[None, :], np.arange(swath.lines)[:, None])
    land = _land()
    row = np.clip((90 - latitude) * _PER_DEGREE, 0, land.shape[0] - 1).astype(int)
    column = np.clip((longitude + 180) * _PER_DEGREE, 0, land.shape[1] - 1).astype(int)
    ground = np.where(land[row, column] & coasts, 105.0, 35.0)
    random = np.random.default_rng(1)
    noise = random.standard_normal(ground.shape)

    def field(size: int) -> Any:
        """Something as uneven as clouds, with details of about this size."""
        rough = max(1, size // 3)
        small = np.pad(noise, ((0, 3), (0, 3)), mode="wrap")[
            : swath.lines // rough + 3, : WIDTH // rough + 3
        ]
        smooth = ndimage.gaussian_filter(small, size / rough)
        y, x = np.ogrid[: swath.lines, :WIDTH]
        down, right = (y // rough, x // rough)
        fy, fx = y % rough / rough, x % rough / rough
        top = smooth[down, right] * (1 - fx) + smooth[down, right + 1] * fx
        bottom = smooth[down + 1, right] * (1 - fx) + smooth[down + 1, right + 1] * fx
        return (top * (1 - fy) + bottom * fy) / smooth.std()

    cover = field(60) + 0.6 * field(15) + 0.3 * field(4)
    cover = np.clip((cover - np.quantile(cover, 1 - clouds)) * 1.5, 0, 1) if clouds else 0 * cover
    image = ground * (1 - cover) + (190 + 25 * field(6)) * cover + 6 * field(3) + 3 * noise
    return np.clip(ndimage.gaussian_filter(image, 0.6), 1, 255).astype(np.uint8)
