"""Measure an echo in the samples, which gives better times than the spectra that found it."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy import signal

from radiokit.dsp.types import ComplexArray, Float64Array
from radiokit.meteors.channel import NARROW_RATE
from radiokit.meteors.echo import (
    PICTURE_DB,
    PICTURE_FLOOR_DB,
    REFERENCE_HZ,
    Echo,
    Picture,
)

__all__ = ["Path", "Sweep", "db", "find_sweep", "measure", "refine", "thin"]

_NFFT = 1024
_BIN_HZ = NARROW_RATE / _NFFT
#: How far around the coarse frequency the exact one is looked for, in bins.
_AROUND = 5

#: Short spectra for echoes whose frequency rushes: 8 ms long, one every 2 ms.
_SHORT = 128
_SHORT_HOP = 32
_SHORT_BIN_HZ = NARROW_RATE / _SHORT
#: Times the noise that the strongest frequency must reach in one of them.
_SHORT_LIMIT = 12.0
#: A sweep covers at least this much...
_SWEEP_HZ = 250.0
#: ...within at least this time and at most that time.
_SWEEP_S = (0.012, 0.8)

#: Most times and frequencies in a picture.
_PICTURE_ROWS = 90
_PICTURE_WIDTH = 64


def db(ratio: float) -> float:
    """A ratio of powers in dB."""
    return 10 * math.log10(max(ratio, 1e-12))


@dataclass(frozen=True)
class Path:
    """Frequency of an echo over time.

    Attributes:
        times: In seconds from the first sample.
        shifts: In Hz from the carrier.
        weights: Strength at these times.
    """

    times: Float64Array
    shifts: Float64Array
    weights: Float64Array


@dataclass(frozen=True)
class Sweep:
    """The beginning of an echo whose frequency rushes, from the meteor itself."""

    begin_s: float
    end_s: float
    from_hz: float
    to_hz: float

    def at(self, t: Float64Array) -> Float64Array:
        return np.interp(t, [self.begin_s, self.end_s], [self.from_hz, self.to_hz])


def refine(
    x: ComplexArray, starts: Float64Array, bins: Float64Array, window: Float64Array, scale: float
) -> Path:
    """The frequency between the steps of the spectra.

    Args:
        starts: First samples of the spectra in which the echo was seen.
        bins: Its frequency in them, in steps of the spectrum from the carrier.
        window, scale: Those of the spectra.
    """
    wanted = starts[(starts >= 0) & (starts + _NFFT <= x.size)].astype(np.int64)
    if not wanted.size:
        wanted = np.zeros(1, dtype=np.int64)
    near = np.interp(wanted, starts, bins)
    spectra = np.fft.fft(x[wanted[:, None] + np.arange(_NFFT)] * window, axis=1)
    power = np.abs(np.fft.fftshift(spectra, axes=1)) ** 2 * scale
    times, shifts, weights = [], [], []
    for row, middle, sample in zip(power, near, wanted, strict=True):
        center = round(float(middle)) + _NFFT // 2
        low = max(1, center - _AROUND)
        best = low + int(np.argmax(row[low : center + _AROUND + 1]))
        best = min(best, _NFFT - 2)
        a, b, c = (math.log(max(float(v), 1e-30)) for v in row[best - 1 : best + 2])
        bend = a - 2 * b + c
        between = 0.5 * (a - c) / bend if bend < 0 else 0.0
        times.append((sample + _NFFT / 2) / NARROW_RATE)
        shifts.append((best - _NFFT // 2 + min(max(between, -0.5), 0.5)) * _BIN_HZ)
        weights.append(float(row[best]))
    return Path(np.array(times), np.array(shifts), np.array(weights))


def find_sweep(x: ComplexArray, noise: float, low_hz: float, high_hz: float) -> Sweep | None:
    """Look for a frequency that rushes along, within these limits.

    Args:
        noise: Power per Hz.
    """
    if x.size < 4 * _SHORT:
        return None
    window = signal.get_window("hann", _SHORT)
    frames = np.lib.stride_tricks.sliding_window_view(x, _SHORT)[::_SHORT_HOP] * window
    power = np.abs(np.fft.fftshift(np.fft.fft(frames, axis=1), axes=1)) ** 2
    ratio = power / (NARROW_RATE * float(np.sum(window**2)) * noise)
    ratio /= np.maximum(np.median(ratio, axis=1, keepdims=True), 1.0)  # clicks
    shifts = (np.arange(_SHORT) - _SHORT // 2) * _SHORT_BIN_HZ
    chosen = (shifts >= low_hz - 500) & (shifts <= high_hz + 500)
    ratio, shifts = ratio[:, chosen], shifts[chosen]
    best = np.argmax(ratio, axis=1)
    strong = ratio[np.arange(len(ratio)), best] > _SHORT_LIMIT
    at = np.flatnonzero(strong)
    if at.size < 6:
        return None
    # The first stretch without a jump in time or frequency that goes far enough.
    jumps = np.flatnonzero((np.diff(at) > 6) | (np.abs(np.diff(best[at])) > 3)) + 1
    for run in np.split(at, jumps):
        f = shifts[best[run]]
        if run.size < 6 or np.ptp(f) < _SWEEP_HZ:
            continue
        t = (run * _SHORT_HOP + _SHORT / 2) / NARROW_RATE
        final = float(np.median(f[-max(3, run.size // 5) :]))
        away = np.abs(f - final) > _SHORT_BIN_HZ
        if not away[0]:
            continue
        # It ends where the frequency first gets to where it stays.
        arrived = int(np.argmin(away)) if not away.all() else run.size - 1
        t, f = t[: arrived + 1], f[: arrived + 1]
        took = float(t[-1] - t[0])
        if t.size < 5 or not _SWEEP_S[0] <= took <= _SWEEP_S[1]:
            continue
        slope, offset = np.polyfit(t, f, 1)
        if np.corrcoef(t, f)[0, 1] ** 2 < 0.8 or abs(slope * took) < _SWEEP_HZ * 0.8:
            continue
        ends = (float(slope * t[0] + offset), float(slope * t[-1] + offset))
        return Sweep(float(t[0]), float(t[-1]), *ends)
    return None


def measure(
    x: ComplexArray,
    begin_s: float,
    path: Path,
    noise: float,
    peak: float,
    within: tuple[float, float],
    fast: bool = False,
) -> Echo:
    """Measure an echo.

    Args:
        x: Samples from before it began until after it ended.
        begin_s: Time of the first of them.
        path: Its frequency.
        noise: Power per Hz.
        peak: Its approximate greatest strength, as a power.
        within: Between which seconds of ``x`` it is.
        fast: Its frequency rushes, so the picture needs short spectra.
    """
    t = np.arange(x.size) / NARROW_RATE
    y = x * np.exp(-2j * np.pi * np.cumsum(np.interp(t, path.times, path.shifts)) / NARROW_RATE)
    # Average over as little time as the strength allows.
    span = _NFFT
    while span > 128 and peak / (noise * NARROW_RATE / (span // 2)) > 20:
        span //= 2
    step = span // 8
    total = np.cumsum(np.concatenate([np.zeros(span // 2 + 1), y, np.zeros(span // 2)]))
    envelope = np.abs((total[span:] - total[:-span])[::step] / span) ** 2
    background = noise * NARROW_RATE / span
    # Noise alone rarely exceeds this. A strong echo needs no such sensitivity, and its shorter
    # averages offer noise more chances.
    limit = background * min(max(5.0, 0.4 * peak / background), 9.0)
    at = np.arange(envelope.size) * step / NARROW_RATE
    inside = (at >= within[0]) & (at <= within[1])
    if not inside.any():
        inside[:] = True
    greatest = float(envelope[inside].max())
    high = np.flatnonzero(inside & (envelope > max(limit, greatest / 16)))
    low = np.flatnonzero(inside & (envelope > limit))
    if not high.size or not low.size:
        high = low = np.flatnonzero(envelope == greatest)
    start, stop = float(at[high[0]]), float(max(at[low[-1]], at[high[-1]]))
    stop = max(stop, _weak_end(y, noise, stop, float(within[1])))
    during = (path.times >= start) & (path.times <= stop)
    shift, drift, smooth, points = _fit(path, during, start)
    strength = np.array([db(e / (noise * REFERENCE_HZ)) for e in envelope])
    curve, curve_from, curve_step = thin(at, strength, start - 0.4, stop + 0.4)
    piece = y[round(start * NARROW_RATE) : round(stop * NARROW_RATE) + step]
    return Echo(
        start_s=begin_s + start,
        length_s=stop - start,
        peak_db=db(greatest / (noise * REFERENCE_HZ)),
        shift_hz=shift,
        drift_hz_s=drift,
        smooth=smooth,
        width_hz=_width(piece, noise),
        decay_db_s=_decay(at, envelope, stop, limit, span / NARROW_RATE),
        path=points,
        curve=curve,
        curve_start_s=curve_from - start,
        curve_step_s=curve_step,
        picture=_picture(x, start, stop, [f for _, f in points], noise, 256 if fast else _NFFT),
    )


def _picture(
    x: ComplexArray, start: float, stop: float, shifts: list[float], noise: float, size: int
) -> Picture:
    """A small spectrum from a little before until a little after the echo."""
    begin = max(0, round((start - 0.4) * NARROW_RATE) - size // 2)
    last = min(x.size - size, round((stop + 0.4) * NARROW_RATE) - size // 2)
    hop = max(size // 8, math.ceil((last - begin) / _PICTURE_ROWS))
    at = begin + hop * np.arange(max(1, (last - begin) // hop + 1))
    # Each row shows the strongest of a few spectra, so that nothing short is missed.
    parts = min(8, max(1, hop // (size // 4)))
    window = signal.get_window("hann", size)
    scale = 1 / (NARROW_RATE * float(np.sum(window**2)) * noise)
    middle, reach = (min(shifts) + max(shifts)) / 2, max(200.0, np.ptp(shifts) / 2 + 150)
    freqs = (np.arange(size) - size // 2) * NARROW_RATE / size
    chosen = np.flatnonzero(np.abs(freqs - middle) <= reach)
    group = math.ceil(chosen.size / _PICTURE_WIDTH)
    chosen = chosen[: chosen.size // group * group]
    level = np.zeros((at.size, chosen.size // group))
    for part in range(parts):
        starts = np.minimum(at + part * hop // parts, x.size - size).clip(0)
        spectra = np.fft.fft(x[starts[:, None] + np.arange(size)] * window, axis=1)
        power = np.abs(np.fft.fftshift(spectra, axes=1)[:, chosen]) ** 2 * scale
        np.maximum(level, power.reshape(at.size, -1, group).max(axis=2), out=level)
    steps = (10 * np.log10(np.maximum(level, 1e-3)) - PICTURE_FLOOR_DB) / PICTURE_DB
    return Picture(
        data=np.clip(np.rint(steps), 0, 255).astype(np.uint8).tobytes(),
        width=level.shape[1],
        low_hz=float(freqs[chosen[0]]),
        high_hz=float(freqs[chosen[-1]]),
        start_s=round((float(at[0]) + size / 2) / NARROW_RATE - start, 4),
        step_s=hop / NARROW_RATE,
    )


def _weak_end(y: ComplexArray, noise: float, stop: float, latest: float) -> float:
    """When the last of it was lost in the noise, with a long average that hears weaker signals."""
    span, step = _NFFT, _NFFT // 8
    limit = 5 * noise * NARROW_RATE / span
    begin = max(0, round(stop * NARROW_RATE) - span)
    rest = y[begin : round(latest * NARROW_RATE)]
    if rest.size < 2 * span:
        return stop
    total = np.cumsum(np.concatenate([np.zeros(1), rest]))
    envelope = np.abs((total[span:] - total[:-span])[::step] / span) ** 2
    below = envelope <= limit
    if below[0]:
        return stop
    last = int(np.argmax(below)) - 1 if below.any() else envelope.size - 1
    # The average is still loud for a while after a sudden end.
    late = span / 2 - span * math.sqrt(min(limit / float(envelope[0]), 0.25))
    return (begin + last * step + span / 2 - late) / NARROW_RATE


def _fit(
    path: Path, during: np.ndarray, start: float
) -> tuple[float, float | None, float, tuple[tuple[float, float], ...]]:
    """Mean shift, how fast it changes, how evenly, and the shift over time."""
    if not during.any():
        during = path.weights == np.max(path.weights)
    t, f, w = path.times[during], path.shifts[during], np.sqrt(path.weights[during])
    mean = float(np.average(f, weights=w))
    keep = np.unique(np.linspace(0, t.size - 1, min(t.size, 60)).round().astype(int))
    points = tuple((round(float(t[i] - start), 3), round(float(f[i]), 1)) for i in keep)
    if t.size < 6 or t[-1] - t[0] < 0.2:
        return mean, None, 0.0, points
    slope, offset = np.polyfit(t, f, 1, w=np.sqrt(w))
    left = float(np.average((f - slope * t - offset) ** 2, weights=w))
    whole = float(np.average((f - mean) ** 2, weights=w))
    smooth = max(0.0, 1 - left / whole) if whole > 0 else 0.0
    return mean, float(slope), smooth, points


def thin(
    at: Float64Array, values: Float64Array, begin: float, end: float, most: int = 100
) -> tuple[tuple[float, ...], float, float]:
    """At most this many values between two times: the greatest of each group."""
    chosen = np.flatnonzero((at >= begin) & (at <= end))
    group = max(1, math.ceil(chosen.size / most))
    chosen = chosen[: chosen.size // group * group]
    if not chosen.size:
        return (), begin, 0.0
    greatest = values[chosen].reshape(-1, group).max(axis=1)
    step = float(at[1] - at[0]) if at.size > 1 else 0.0
    return tuple(round(float(v), 1) for v in greatest), float(at[chosen[0]]), step * group


def _width(samples: ComplexArray, noise: float) -> float:
    """Bandwidth at half strength of an echo whose drift was removed."""
    size = min(max(256, 2 ** math.ceil(math.log2(max(samples.size, 1)))), 4096)
    _, power = signal.periodogram(samples, NARROW_RATE, nfft=max(size, samples.size), detrend=False)
    group = max(1, power.size // 4096)
    power = power[: power.size // group * group].reshape(-1, group).mean(axis=1)
    bin_hz = NARROW_RATE / power.size
    power = np.fft.fftshift(power) - noise
    best = int(np.argmax(power))
    half = power[best] / 2
    low, high = best, best
    while low > 0 and power[low - 1] > half:
        low -= 1
    while high < power.size - 1 and power[high + 1] > half:
        high += 1
    return float((high - low + 1) * bin_hz)


def _decay(
    at: Float64Array, envelope: Float64Array, stop: float, limit: float, averaged_s: float
) -> float | None:
    """How evenly fading echoes faded, in dB per second."""
    upto = at <= stop
    if not upto.any():
        return None
    peak = int(np.argmax(np.where(upto, envelope, 0)))
    chosen = (at > at[peak] + averaged_s / 2) & upto & (envelope > limit)
    if chosen.sum() < 6 or np.ptp(at[chosen]) < averaged_s:
        return None
    t, y = at[chosen], 10 * np.log10(envelope[chosen])
    slope, offset = np.polyfit(t, y, 1)
    unexplained = float(np.sum((y - slope * t - offset) ** 2))
    all_of_it = float(np.sum((y - y.mean()) ** 2))
    if slope >= 0 or all_of_it <= 0 or unexplained > 0.25 * all_of_it:
        return None
    return -float(slope) if -slope * np.ptp(t) >= 5 else None
