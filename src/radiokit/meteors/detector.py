"""Find echoes in the narrow band around a carrier.

The band is cut into short overlapping spectra (64 ms long, one every 16 ms). Each spectrum is
divided by a running estimate of the noise at every frequency, so a steady signal, such as an
interference line or a transmitter that is received directly, becomes part of the "noise" and
doesn't count as an echo.

* An echo **starts** where the strength, averaged over 1 to 16 spectra, exceeds a threshold. The
  short average finds short echoes, the long one finds weak ones.
* From there it is **followed** in frequency with a lower threshold, across short fades.
* When it is over, it is **measured** once more in the samples themselves, which gives better times
  than the spectra.

A click or a flash of lightning raises all frequencies at once. Its spectra are divided by how much
they rose, so nothing in them stands out.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy import ndimage, signal

from radiokit.dsp.types import ComplexArray, Float64Array
from radiokit.meteors.channel import NARROW_RATE
from radiokit.meteors.echo import Echo

__all__ = ["BAND_HZ", "HOP_S", "MAX_ECHO_S", "EchoDetector", "db"]

_NFFT = 1024
_HOP = 256
#: Seconds from one spectrum to the next.
HOP_S = _HOP / NARROW_RATE
#: Echoes are looked for this far on both sides of the carrier.
BAND_HZ = 6e3
_BIN_HZ = NARROW_RATE / _NFFT
_HALF_BINS = round(BAND_HZ / _BIN_HZ)
#: Spectra that are analyzed together.
_BATCH = 16
#: Bandwidth that strengths refer to.
REFERENCE_HZ = 25.0

#: Spectra averaged, and how many times the noise that average must reach to start an echo. A single
#: spectrum of noise varies much, an average less. Together they stay well below one false echo per
#: hour, see ``tests/test_meteors_detection.py``.
_START = {1: 21.5, 4: 12.0, 8: 7.4, 16: 5.1}
#: To follow an echo, the average of this many spectra must stay above this many times the noise.
_FOLLOW_SPECTRA = 8
_FOLLOW = 3.8
#: How far an echo may move in frequency from one spectrum to the next, in bins.
_REACH = 4
#: An echo has ended when it was gone for this long. Shorter fades are part of it.
_HANG = round(0.75 / HOP_S)
#: Anything this close to an echo belongs to it, in bins.
_NEAR = 10
#: A signal that lasts longer than this is there to stay, and becomes part of the noise estimate.
MAX_ECHO_S = 150.0
#: Two echoes that share a frequency for this long are one.
_SHARED = round(0.5 / HOP_S)

#: The noise estimate starts with this much signal, and then follows with this time constant.
_LEARN = round(3.0 / HOP_S)
_NOISE_S = 15.0
#: One spectrum counts for at most this many times the noise in the estimate...
_NOISE_CLIP = 4.0
#: ...which lowers the mean of noise by this factor.
_CLIP_BIAS = 1 - math.exp(-_NOISE_CLIP)
#: A steady signal also covers its neighbors, so that it may drift, in bins.
_DRIFT_BINS = 3
#: A spectrum is disturbed if all of it rises this far over the noise.
_DISTURBED = 2.0


def db(ratio: float) -> float:
    """A ratio of powers in dB."""
    return 10 * math.log10(max(ratio, 1e-12))


@dataclass
class _Track:
    """An echo that is being followed. Spectra are counted from the start of the stream."""

    first: int
    last: int
    bin: int
    #: Greatest strength in one spectrum, in times the noise.
    peak: float
    #: The same for the latest spectra, which decides how far its sidebands reach.
    recent: float
    path: list[tuple[int, int]] = field(default_factory=list)
    shared: int = 0
    disturbed: int = 0


class EchoDetector:
    """Finds echoes in samples of :class:`~radiokit.meteors.channel.NarrowBand`.

    Times are seconds of the stream: the first sample is at 0, and lost samples count.
    """

    def __init__(self) -> None:
        self._window = signal.get_window("hann", _NFFT).astype(np.float32)
        #: Turns the square of a spectrum into power per Hz.
        self._scale = 1.0 / (NARROW_RATE * float(np.sum(self._window**2)))
        self._noise: Float64Array | None = None
        self._learning: list[Float64Array] = []
        self._position = 0
        self._tracks: list[_Track] = []
        self._settling: list[tuple[int, int]] = []  # frequencies, and until which spectrum
        self._restart(0)

    def _restart(self, position: int) -> None:
        """Begin a piece of stream without gaps at this sample."""
        self._origin = position  # of spectrum 0
        self._frame = 0  # the next spectrum
        self._settling = []
        self._pending: ComplexArray = np.zeros(0, dtype=np.complex64)
        self._kept: ComplexArray = np.zeros(0, dtype=np.complex64)  # for measuring
        self._kept_from = position
        self._history = np.ones((max(_START) - 1, 2 * _HALF_BINS + 1))

    # -- what it knows -------------------------------------------------------------------------
    @property
    def position_s(self) -> float:
        """How much of the stream it has seen."""
        return self._position / NARROW_RATE

    @property
    def ready(self) -> bool:
        """Whether the noise is known. Before that, nothing is detected."""
        return self._noise is not None

    @property
    def noise_db(self) -> float | None:
        """Typical noise per Hz, relative to full scale."""
        return None if self._noise is None else db(float(np.median(self._noise)))

    # -- input ---------------------------------------------------------------------------------
    def process(self, samples: ComplexArray) -> list[Echo]:
        """Analyze the next samples and return the echoes that have ended."""
        self._position += samples.size
        self._pending = np.concatenate([self._pending, samples])
        needed = _NFFT + (_BATCH - 1) * _HOP
        found: list[Echo] = []
        while self._pending.size >= needed:
            step = _BATCH * _HOP
            power = self._spectra(self._pending[:needed])
            self._keep(self._pending[:step])
            self._pending = self._pending[step:]
            found += self._analyze(power)
        return found

    def skip(self, lost: int) -> list[Echo]:
        """Samples were lost. What was heard before the gap ends there."""
        found = self.flush()
        self._position += lost
        self._restart(self._position)
        return found

    def flush(self) -> list[Echo]:
        """The stream ends: return the echoes that were still being followed."""
        self._keep(self._pending)
        self._pending = self._pending[:0]
        tracks, self._tracks = self._tracks, []
        return [e for t in tracks if (e := self._measure(t)) is not None]

    def _keep(self, samples: ComplexArray) -> None:
        first = min((t.first for t in self._tracks), default=self._frame)
        needed_from = self._origin + max(0, first * _HOP - round(1.5 * NARROW_RATE))
        drop = min(max(0, needed_from - self._kept_from), self._kept.size)
        self._kept = np.concatenate([self._kept[drop:], samples])
        self._kept_from += drop

    def _spectra(self, samples: ComplexArray) -> Float64Array:
        """Power per Hz, one row per spectrum and one column per frequency of the band."""
        frames = np.lib.stride_tricks.sliding_window_view(samples, _NFFT)[::_HOP]
        spectra = np.fft.fft(frames * self._window, axis=1)
        band = np.concatenate([spectra[:, -_HALF_BINS:], spectra[:, : _HALF_BINS + 1]], axis=1)
        return np.asarray((band.real**2 + band.imag**2) * self._scale, dtype=np.float64)

    # -- detection -----------------------------------------------------------------------------
    def _analyze(self, power: Float64Array) -> list[Echo]:
        first, self._frame = self._frame, self._frame + len(power)
        if self._noise is None:
            self._learn(power)
            return []
        floor = ndimage.maximum_filter1d(self._noise, 2 * _DRIFT_BINS + 1)
        ratio = power / floor
        level = np.median(ratio, axis=1) / math.log(2)
        ratio /= np.maximum(level, 1.0)[:, None]
        rows = np.concatenate([self._history, ratio])
        self._history = rows[len(power) :]
        total = np.cumsum(np.concatenate([np.zeros((1, rows.shape[1])), rows]), axis=0)
        now = np.arange(len(rows) - len(power), len(rows)) + 1
        means = {n: (total[now] - total[now - n]) / n for n in _START}
        excess = np.max([means[n] / limit for n, limit in _START.items()], axis=0)
        starts = excess.max(axis=1) > 1
        follow = means[_FOLLOW_SPECTRA]

        found: list[Echo] = []
        for i in range(len(power)):
            frame = first + i
            if self._tracks:
                found += self._follow(frame, ratio[i], follow[i], bool(level[i] > _DISTURBED))
            if starts[i]:
                self._start(frame, ratio[i], excess[i])
        self._settling = [(b, until) for b, until in self._settling if until > self._frame]
        self._update_noise(power)
        return found

    def _learn(self, power: Float64Array) -> None:
        self._learning.append(power)
        if sum(len(p) for p in self._learning) >= _LEARN:
            middle = np.median(np.concatenate(self._learning), axis=0) / math.log(2)
            self._noise = np.maximum(ndimage.uniform_filter1d(middle, 3), 1e-30)
            self._learning = []

    def _follow(
        self, frame: int, ratio: Float64Array, follow: Float64Array, disturbed: bool
    ) -> list[Echo]:
        found: list[Echo] = []
        for track in list(self._tracks):
            low = max(0, track.bin - _REACH)
            near = follow[low : track.bin + _REACH + 1]
            best = int(np.argmax(near))
            strength = float(np.max(ratio[low : track.bin + _REACH + 1]))
            track.recent = max(strength, track.recent * 0.8)
            track.disturbed += disturbed
            if near[best] > _FOLLOW:
                track.bin = low + best
                track.last = frame
                track.peak = max(track.peak, strength)
                track.path.append((frame, track.bin))
            elif frame - track.last > _HANG:
                self._tracks.remove(track)
                echo = self._measure(track)
                if echo is not None:
                    found.append(echo)
                continue
            if (frame - track.first) * HOP_S > MAX_ECHO_S:
                self._tracks.remove(track)
                echo = self._measure(track)
                self._accept_as_steady(track, frame, follow)
                if echo is not None:
                    found.append(echo)
        return found + self._join(frame)

    def _join(self, frame: int) -> list[Echo]:
        """Two that have moved to the same frequency are one from there on."""
        found: list[Echo] = []
        for older, younger in zip(self._tracks, self._tracks[1:], strict=False):
            if abs(older.bin - younger.bin) > 1 or younger.last != frame:
                younger.shared = 0
                continue
            younger.shared += 1
            if younger.shared < _SHARED:
                continue
            self._tracks.remove(younger)
            younger.last = frame - younger.shared
            if younger.last - younger.first > _SHARED:
                echo = self._measure(younger)
                if echo is not None:
                    found.append(echo)
            break  # the rest in the next spectrum
        return found

    def _covered(self, ratio: Float64Array) -> Float64Array:
        """How strong a signal must be to be more than a sideband of an echo that is known."""
        bins = np.arange(ratio.size)
        limit = np.zeros(ratio.size)
        for track in self._tracks:
            away = np.abs(bins - track.bin)
            skirt = np.where(away <= _NEAR, np.inf, 4.0 / np.maximum(away, 1) ** 2)
            np.maximum(limit, max(track.recent, float(ratio[track.bin])) * skirt, out=limit)
        for middle, _ in self._settling:
            limit[max(0, middle - _NEAR) : middle + _NEAR + 1] = np.inf
        return limit

    def _start(self, frame: int, ratio: Float64Array, excess: Float64Array) -> None:
        for _ in range(8):
            clear = np.where(excess * min(_START.values()) > self._covered(ratio), excess, 0.0)
            best = int(np.argmax(clear))
            if clear[best] <= 1:
                return
            strength = float(np.max(ratio[max(0, best - 1) : best + 2]))
            track = _Track(
                first=max(0, frame - _FOLLOW_SPECTRA + 1),
                last=frame,
                bin=best,
                peak=strength,
                recent=max(strength, float(excess[best]) * min(_START.values())),
            )
            track.path.append((frame, best))
            self._tracks.append(track)

    def _accept_as_steady(self, track: _Track, frame: int, follow: Float64Array) -> None:
        """This lasts too long to be an echo: from now on it is part of the noise."""
        assert self._noise is not None
        near = slice(max(0, track.bin - _DRIFT_BINS), track.bin + _DRIFT_BINS + 1)
        self._noise[near] *= np.maximum(follow[near], 1.0)
        # The averages still contain spectra from before, so nothing new starts here for a moment.
        self._settling.append((track.bin, frame + 3 * _BATCH))

    def _update_noise(self, power: Float64Array) -> None:
        assert self._noise is not None
        ratio = power / self._noise
        change = np.minimum(ratio, _NOISE_CLIP).mean(axis=0) / _CLIP_BIAS - 1
        # An echo doesn't become part of the noise, however long it lasts.
        change[self._covered(ratio[-1]) > 0.5] = 0.0
        self._noise *= 1 + change * (len(power) * HOP_S / _NOISE_S)

    # -- measurement ---------------------------------------------------------------------------
    def _measure(self, track: _Track) -> Echo | None:
        """Look at an echo again, in the samples."""
        assert self._noise is not None
        noise = float(self._noise[max(0, track.bin - 1) : track.bin + 2].mean())
        margin = round(0.5 * NARROW_RATE)
        begin = self._origin + track.first * _HOP - margin
        end = self._origin + track.last * _HOP + _NFFT + margin
        begin = max(begin, self._kept_from)
        available = np.concatenate([self._kept, self._pending[: _NFFT + margin]])
        x = available[begin - self._kept_from : end - self._kept_from]
        if x.size < _NFFT:
            return None
        times, shifts, weights = self._refine(track, x, begin)
        t = np.arange(x.size) / NARROW_RATE
        steady = np.interp(t, times, shifts)
        y = x * np.exp(-2j * np.pi * np.cumsum(steady) / NARROW_RATE)

        # Average over as little time as the strength allows.
        power = track.peak * noise * _BIN_HZ * 1.5
        span = _NFFT
        while span > 128 and power / (noise * NARROW_RATE / (span // 2)) > 20:
            span //= 2
        step = span // 8
        total = np.cumsum(np.concatenate([np.zeros(span // 2 + 1), y, np.zeros(span // 2)]))
        envelope = np.abs((total[span:] - total[:-span])[::step] / span) ** 2
        background = noise * NARROW_RATE / span
        # Noise alone rarely exceeds this. A strong echo needs no such sensitivity, and its shorter
        # averages offer noise more chances.
        limit = background * min(max(5.0, 0.4 * power / background), 9.0)
        at = np.arange(envelope.size) * step / NARROW_RATE
        # The first and last times it was followed, with some room for how that was averaged.
        room = 2 * _NFFT / NARROW_RATE
        path_from = (self._origin + track.path[0][0] * _HOP - begin) / NARROW_RATE
        path_to = (self._origin + track.last * _HOP + _NFFT - begin) / NARROW_RATE
        inside = (at >= path_from - room - _FOLLOW_SPECTRA * HOP_S) & (at <= path_to + room)
        if not inside.any():
            return None
        greatest = float(envelope[inside].max())
        high = np.flatnonzero(inside & (envelope > max(limit, greatest / 16)))
        low = np.flatnonzero(inside & (envelope > limit))
        if not high.size:
            high = low = np.flatnonzero(envelope == greatest)
        start, stop = float(at[high[0]]), float(max(at[low[-1]], at[high[-1]]))
        length = stop - start
        during = (times >= start) & (times <= stop)
        shift, drift, path = self._fit(times, shifts, weights, during, start)
        strength = np.array([db(e / (noise * REFERENCE_HZ)) for e in envelope])
        curve, curve_from, curve_step = _thin(at, strength, start - 0.4, stop + 0.4)
        piece = y[round(start * NARROW_RATE) : round(stop * NARROW_RATE) + step]
        return Echo(
            start_s=begin / NARROW_RATE + start,
            length_s=length,
            peak_db=db(greatest / (noise * REFERENCE_HZ)),
            shift_hz=shift,
            drift_hz_s=drift,
            width_hz=_width(piece, noise),
            decay_db_s=_decay(at, envelope, stop, limit, span / NARROW_RATE),
            path=path,
            curve=curve,
            curve_start_s=curve_from - start,
            curve_step_s=curve_step,
        )

    def _refine(
        self, track: _Track, x: ComplexArray, begin: int
    ) -> tuple[Float64Array, Float64Array, Float64Array]:
        """Its frequency over time, between the steps of the spectra, and the strength there."""
        assert self._noise is not None
        frames = np.array([f for f, _ in track.path])
        bins = np.array([b for _, b in track.path])
        starts = self._origin + frames * _HOP - begin
        # The path comes from averages that end at a spectrum, so look a little earlier, too.
        wanted = np.unique(np.concatenate([starts, starts[0] - _HOP * np.arange(1, 6)]))
        wanted = wanted[(wanted >= 0) & (wanted + _NFFT <= x.size)]
        if not wanted.size:
            wanted = np.array([0])
        near = np.interp(wanted, starts, bins)
        spectra = np.fft.fft(x[wanted[:, None] + np.arange(_NFFT)] * self._window, axis=1)
        power = np.abs(np.fft.fftshift(spectra, axes=1)) ** 2 * self._scale
        times, shifts, weights = [], [], []
        for row, middle, sample in zip(power, near, wanted, strict=True):
            center = round(middle) - _HALF_BINS + _NFFT // 2
            low = max(1, center - _REACH - 1)
            best = low + int(np.argmax(row[low : center + _REACH + 2]))
            best = min(best, _NFFT - 2)
            a, b, c = (math.log(max(float(v), 1e-30)) for v in row[best - 1 : best + 2])
            bend = a - 2 * b + c
            between = 0.5 * (a - c) / bend if bend < 0 else 0.0
            times.append((sample + _NFFT / 2) / NARROW_RATE)
            shifts.append((best - _NFFT // 2 + min(max(between, -0.5), 0.5)) * _BIN_HZ)
            weights.append(float(row[best]))
        return np.array(times), np.array(shifts), np.array(weights)

    @staticmethod
    def _fit(
        times: Float64Array,
        shifts: Float64Array,
        weights: Float64Array,
        during: Any,
        start: float,
    ) -> tuple[float, float | None, tuple[tuple[float, float], ...]]:
        """Mean shift, how fast it changes, and the shift over time."""
        if not during.any():
            during = weights == np.max(weights)
        t, f, w = times[during], shifts[during], np.sqrt(weights[during])
        mean = float(np.average(f, weights=w))
        keep = np.unique(np.linspace(0, t.size - 1, min(t.size, 60)).round().astype(int))
        path = tuple((round(float(t[i] - start), 3), round(float(f[i]), 1)) for i in keep)
        if t.size < 6 or t[-1] - t[0] < 0.1:
            return mean, None, path
        slope = float(np.polyfit(t - t[0], f, 1, w=np.sqrt(w))[0])
        return mean, slope, path


def _thin(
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
