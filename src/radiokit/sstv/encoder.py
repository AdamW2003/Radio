"""Turn a picture into an SSTV signal: for tests and for the simulated radio.

radiokit only receives; this never drives a transmitter.
"""

from __future__ import annotations

import math
from collections.abc import Iterator

import numpy as np
from numpy.typing import NDArray

from radiokit.dsp.types import Float64Array, FloatArray
from radiokit.sstv.modes import (
    BIT_ONE_HZ,
    BIT_ZERO_HZ,
    BLACK_HZ,
    HEADER,
    LEADER_HZ,
    ODD_SEPARATOR_HZ,
    SYNC_HZ,
    VIS_BIT_S,
    SstvMode,
    level_to_hz,
    rgb_to_ycc,
    vis_bits,
)

__all__ = ["color_card", "encode_audio", "fit_image", "tones"]

#: Tones as (durations in seconds, frequencies in Hz).
Tones = tuple[Float64Array, Float64Array]


def fit_image(image: NDArray[np.uint8], mode: SstvMode) -> NDArray[np.uint8]:
    """Resize an RGB picture to the mode's size (nearest pixel)."""
    h, w = image.shape[:2]
    rows = (np.arange(mode.height) + 0.5) * h / mode.height
    cols = (np.arange(mode.width) + 0.5) * w / mode.width
    out: NDArray[np.uint8] = image[rows.astype(int)][:, cols.astype(int)]
    return out


def color_card(mode: SstvMode) -> NDArray[np.uint8]:
    """A test card: color bars, a gray ramp, a grid for judging slant, and a circle."""
    h, w = mode.height, mode.width
    y, x = np.mgrid[0:h, 0:w]
    image = np.zeros((h, w, 3), np.uint8)
    bars = np.array(
        [[235, 235, 235], [235, 235, 16], [16, 235, 235], [16, 235, 16],
         [235, 16, 235], [235, 16, 16], [16, 16, 235], [16, 16, 16]], np.uint8
    )  # fmt: skip
    image[:] = bars[x * 8 // w]
    lower = y > 0.62 * h
    ramp = (x * 255 // (w - 1)).astype(np.uint8)
    image[lower] = ramp[lower][:, None]
    grid = (y > 0.8 * h) & (((x + w // 32) % (w // 16) < w // 160 + 1) | (y % (h // 16) < 2))
    image[y > 0.8 * h] = (24, 40, 72)
    image[grid] = (240, 240, 240)
    radius = np.hypot(x - w / 2, y - 0.4 * h)
    image[np.abs(radius - 0.3 * h) < h / 80] = (255, 255, 255)
    return image


def tones(image: NDArray[np.uint8], mode: SstvMode, header: bool = True) -> Iterator[Tones]:
    """The signal as constant-frequency pieces: the header, then one item per sync pulse."""
    if image.shape != (mode.height, mode.width, 3):
        raise ValueError(f"{mode.label} needs a {mode.width}x{mode.height} RGB picture")
    if header:
        bits = [BIT_ONE_HZ if b else BIT_ZERO_HZ for b in vis_bits(mode.vis)]
        parts = [*HEADER, *((VIS_BIT_S, f) for f in (SYNC_HZ, *bits, SYNC_HZ))]
        yield np.array([p[0] for p in parts]), np.array([p[1] for p in parts])
    ycc = rgb_to_ycc(image)
    for k in range(mode.periods):
        first = k * mode.lines_per_sync
        pair = ycc[first - first % 2 :][:2]
        levels = {
            "y0": ycc[first, :, 0],
            "y1": ycc[min(first + 1, mode.height - 1), :, 0],
            "ry": pair[..., 1].mean(axis=0),
            "by": pair[..., 2].mean(axis=0),
        }
        levels["c"] = levels["by" if first % 2 else "ry"]
        durations: list[Float64Array] = [np.array([mode.sync_s, mode.porch_s])]
        frequencies: list[Float64Array] = [np.array([SYNC_HZ, BLACK_HZ])]
        for scan in mode.scans:
            if scan.channel == "c" and mode.separator is not None:
                start, length = mode.separator
                durations.append(np.array([length, scan.start_s - start - length]))
                frequencies.append(
                    np.array([ODD_SEPARATOR_HZ if first % 2 else BLACK_HZ, LEADER_HZ])
                )
            durations.append(np.full(mode.width, scan.duration_s / mode.width))
            frequencies.append(level_to_hz(levels[scan.channel]))
        yield np.concatenate(durations), np.concatenate(frequencies)


def encode_audio(
    image: NDArray[np.uint8],
    mode: SstvMode,
    sample_rate: float = 48_000,
    *,
    amplitude: float = 0.8,
    clock_error: float = 0.0,
    header: bool = True,
) -> FloatArray:
    """The whole transmission as audio.

    ``clock_error`` stretches time by that fraction, like a sender whose clock runs slow.
    """
    pieces = list(tones(image, mode, header))
    ends = np.cumsum(np.concatenate([d for d, _ in pieces])) * (1.0 + clock_error)
    freqs = np.concatenate([f for _, f in pieces])
    t = (np.arange(math.floor(ends[-1] * sample_rate)) + 0.5) / sample_rate
    f = freqs[np.minimum(np.searchsorted(ends, t, side="right"), freqs.size - 1)]
    phase = 2.0 * math.pi * np.cumsum(f) / sample_rate
    return (amplitude * np.sin(phase)).astype(np.float32)
