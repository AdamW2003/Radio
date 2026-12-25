"""Find echoes in the narrow band around a carrier.

The band is cut into short overlapping spectra (64 ms long, one every 16 ms). Each spectrum is
divided by a running estimate of the noise at every frequency, so a steady signal, such as an
interference line or a transmitter that is received directly, becomes part of the "noise" and
doesn't count as an echo.

* An echo **starts** where the strength, averaged over 1 to 16 spectra, exceeds a threshold. The
  short average finds short echoes, the long one finds weak ones.
* From there it is **followed** in frequency with a lower threshold, across short fades.
* When it is over, it is **measured** once more in the samples themselves, see
  :mod:`~radiokit.meteors.measure`.
* What **began at the same moment** is looked at together. The meteor itself, not its trail, can
  cause a frequency that rushes through the band, which the spectra see as many short pieces. Many
  frequencies at once are interference.

A click or a flash of lightning raises all frequencies at once. Its spectra are divided by how much
they rose, so nothing in them stands out.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Protocol

import numpy as np
from numpy.typing import NDArray
from scipy import ndimage, signal

from radiokit.dsp.types import ComplexArray, Float64Array
from radiokit.meteors.channel import NARROW_RATE
from radiokit.meteors.echo import PICTURE_DB, PICTURE_FLOOR_DB, Echo
from radiokit.meteors.measure import Path, Sweep, db, find_sweep, measure, refine

__all__ = [
    "BAND_HZ",
    "HOP_S",
    "MAX_ECHO_S",
    "ROW_BINS",
    "ROW_DB",
    "ROW_FLOOR_DB",
    "ROW_S",
    "Detector",
    "EchoDetector",
    "Row",
    "as_row",
]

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

#: Echoes that begin at most this long after each other are looked at together.
_TOGETHER = round(0.3 / HOP_S)
#: This many that begin within a moment, spread over so many bins, are one burst of interference.
_BURST = 5
_BURST_SPECTRA = round(0.15 / HOP_S)
_BURST_BINS = round(1500 / _BIN_HZ)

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


#: A row of the display covers this many seconds...
ROW_S = _BATCH * HOP_S
#: ...and has one byte per frequency: so many dB per step above this level. 0 dB is the noise.
ROW_BINS = 2 * _HALF_BINS + 1
ROW_DB = PICTURE_DB
ROW_FLOOR_DB = PICTURE_FLOOR_DB
#: Rows that are kept if nobody takes them.
_MOST_ROWS = 256

#: When it ended, in seconds of the stream, and the greatest strength at every frequency.
Row = tuple[float, NDArray[np.uint8]]


def as_row(time_s: float, ratio: Float64Array) -> Row:
    """Strengths, in times the noise, as a row of the display."""
    level = (10 * np.log10(np.maximum(ratio, 1e-3)) - ROW_FLOOR_DB) / ROW_DB
    return time_s, np.clip(np.rint(level), 0, 255).astype(np.uint8)


class Detector(Protocol):
    """Finds echoes in the band around a transmitter's frequency.

    Times are seconds of the stream: the first sample is at 0, and lost samples count.
    """

    #: Sample rate of the band it needs.
    rate: float
    #: How far the display reaches on both sides.
    half_width_hz: float
    #: Rows for the display that nobody has taken yet.
    rows: deque[Row]

    @property
    def position_s(self) -> float:
        """How much of the stream it has seen."""

    @property
    def ready(self) -> bool:
        """Whether the noise is known. Before that, nothing is detected."""

    @property
    def noise_db(self) -> float | None:
        """Typical noise per Hz, relative to full scale."""

    @property
    def following(self) -> int:
        """How many echoes are going on."""

    def process(self, samples: ComplexArray) -> list[Echo]:
        """Analyze the next samples and return the echoes that have ended."""

    def skip(self, lost: int) -> list[Echo]:
        """Samples were lost. What was heard before the gap ends there."""

    def flush(self) -> list[Echo]:
        """The stream ends: return the echoes that were still being followed."""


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
    group: _Group = field(default_factory=lambda: _Group(0, 0))
    shared: int = 0
    disturbed: int = 0


@dataclass
class _Group:
    """Tracks that began together."""

    first: int
    latest: int
    #: Those that are still being followed.
    going_on: int = 0
    done: list[tuple[_Track, Echo]] = field(default_factory=list)


class EchoDetector:
    """The :class:`Detector` for a steady carrier."""

    rate = NARROW_RATE
    half_width_hz = BAND_HZ

    def __init__(self) -> None:
        self.rows: deque[Row] = deque(maxlen=_MOST_ROWS)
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
        self._groups: list[_Group] = []
        self._pending: ComplexArray = np.zeros(0, dtype=np.complex64)
        self._kept: ComplexArray = np.zeros(0, dtype=np.complex64)  # for measuring
        self._kept_from = position
        self._history = np.ones((max(_START) - 1, 2 * _HALF_BINS + 1))

    # -- what it knows -------------------------------------------------------------------------
    @property
    def position_s(self) -> float:
        return self._position / NARROW_RATE

    @property
    def ready(self) -> bool:
        return self._noise is not None

    @property
    def noise_db(self) -> float | None:
        return None if self._noise is None else db(float(np.median(self._noise)))

    @property
    def following(self) -> int:
        return len(self._tracks)

    # -- input ---------------------------------------------------------------------------------
    def process(self, samples: ComplexArray) -> list[Echo]:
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
        found = self.flush()
        self._position += lost
        self._restart(self._position)
        return found

    def flush(self) -> list[Echo]:
        self._keep(self._pending)
        self._pending = self._pending[:0]
        tracks, self._tracks = self._tracks, []
        found = [e for t in tracks for e in self._end(t)]
        self._groups = []
        return found

    def _keep(self, samples: ComplexArray) -> None:
        first = min((g.first for g in self._groups), default=self._frame)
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
        ended = self._origin / NARROW_RATE + self._frame * HOP_S
        self.rows.append(as_row(ended, ratio.max(axis=0)))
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
                found += self._end(track)
                continue
            if (frame - track.first) * HOP_S > MAX_ECHO_S:
                self._tracks.remove(track)
                found += self._end(track)
                self._accept_as_steady(track, frame, follow)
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
            found += self._end(younger, wanted=younger.last - younger.first > _SHARED)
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
            self._join_group(track, frame)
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

    # -- what began together -------------------------------------------------------------------
    def _join_group(self, track: _Track, frame: int) -> None:
        group = self._groups[-1] if self._groups else None
        if group is None or frame - group.latest > _TOGETHER:
            group = _Group(track.first, frame)
            self._groups.append(group)
        group.first = min(group.first, track.first)
        group.latest = frame
        group.going_on += 1
        track.group = group

    def _end(self, track: _Track, wanted: bool = True) -> list[Echo]:
        """A track has ended. Once this is true of all that began with it, return the echoes."""
        group = track.group
        group.going_on -= 1
        echo = self._measure(track) if wanted else None
        if echo is not None:
            group.done.append((track, echo))
        if group.going_on or group not in self._groups:
            return []
        self._groups.remove(group)
        return self._resolve(group)

    def _resolve(self, group: _Group) -> list[Echo]:
        """Which echoes these tracks really are."""
        done = sorted(group.done, key=lambda item: item[0].first)
        if not done:
            return []
        burst = _burst(done)
        if burst:
            strongest = max((e for _, e in burst), key=lambda e: e.peak_db)
            rest = [item for item in done if item not in burst]
            return [replace(strongest, at_once=len(burst)), *(e for _, e in rest)]
        found = [e for _, e in done]
        if len(done) > 1 or _moves(found[0]):
            merged = self._with_sweep(group, done)
            if merged is not None:
                return merged
        return [replace(e, at_once=_beginning_with(e, found)) for e in found]

    def _with_sweep(self, group: _Group, done: list[tuple[_Track, Echo]]) -> list[Echo] | None:
        """If a frequency rushed at the beginning, put its pieces and what followed together."""
        x, begin = self._samples(group.first, group.latest + _FOLLOW_SPECTRA, margin_s=0.15)
        bins = [b - _HALF_BINS for track, _ in done for _, b in track.path[:1]]
        noise = float(np.median(self._noise)) if self._noise is not None else 1.0
        sweep = find_sweep(x, noise, min(bins) * _BIN_HZ, max(bins) * _BIN_HZ)
        if sweep is None:
            return None
        origin = begin / NARROW_RATE
        pieces: list[tuple[_Track, Echo]] = []
        others: list[tuple[_Track, Echo]] = []
        for track, echo in done:
            t0 = echo.start_s - origin
            middle = np.array([min(max(t0, sweep.begin_s), sweep.end_s)])
            first = echo.path[0][1] if echo.path else echo.shift_hz or 0.0
            near = abs(first - float(sweep.at(middle)[0])) < 500
            in_time = sweep.begin_s - 0.15 <= t0 <= sweep.end_s + 0.15
            (pieces if near and in_time else others).append((track, echo))
        if not pieces:
            return None
        longest = max(pieces, key=lambda item: item[1].end_s)
        track, trail = longest
        # What followed is only a trail if it went on after the rush, near where that ended.
        lasts = trail.end_s - origin > sweep.end_s + 0.1
        last = track.last if lasts else group.latest
        x, begin = self._samples(group.first, last)
        shift_s = (begin / NARROW_RATE) - origin
        ticks = np.linspace(sweep.begin_s, sweep.end_s, 12)
        rush = Path(ticks - shift_s, sweep.at(ticks), np.full(12, 1.0))
        path = rush
        if lasts:
            later = self._path(track, x, begin)
            after = later.times > sweep.end_s - shift_s + _NFFT / NARROW_RATE / 2
            path = Path(
                np.concatenate([rush.times, later.times[after]]),
                np.concatenate([rush.shifts, later.shifts[after]]),
                np.concatenate([rush.weights, later.weights[after]]),
            )
        until = (trail.end_s if lasts else origin + sweep.end_s + 0.03) - begin / NARROW_RATE
        within = (sweep.begin_s - shift_s - 0.02, until)
        peak = max(t.peak for t, _ in pieces) * noise * _BIN_HZ * 1.5
        whole = measure(x, begin / NARROW_RATE, path, noise, peak, within, fast=True)
        merged = replace(
            whole,
            shift_hz=trail.shift_hz if not lasts else _mean_after(path, sweep, shift_s),
            drift_hz_s=None,
            smooth=0.0,
            sweep_hz=sweep.to_hz - sweep.from_hz,
            sweep_s=sweep.end_s - sweep.begin_s,
            disturbed=max(e.disturbed for _, e in pieces),
            line_db=trail.line_db,
        )
        return [merged, *(e for _, e in others)]

    # -- measurement ---------------------------------------------------------------------------
    def _samples(self, first: int, last: int, margin_s: float = 0.5) -> tuple[ComplexArray, int]:
        """Samples from before one spectrum until after another, and where they begin."""
        margin = round(margin_s * NARROW_RATE)
        begin = max(self._origin + first * _HOP - margin, self._kept_from)
        end = self._origin + last * _HOP + _NFFT + margin
        available = np.concatenate([self._kept, self._pending[: _NFFT + margin]])
        return available[begin - self._kept_from : end - self._kept_from], begin

    def _path(self, track: _Track, x: ComplexArray, begin: int) -> Path:
        frames = np.array([f for f, _ in track.path], dtype=np.float64)
        bins = np.array([b - _HALF_BINS for _, b in track.path], dtype=np.float64)
        starts = self._origin + frames * _HOP - begin
        # The path comes from averages that end at a spectrum, so look a little earlier, too.
        earlier = starts[0] - _HOP * np.arange(_FOLLOW_SPECTRA, 0, -1)
        starts = np.concatenate([earlier, starts])
        bins = np.concatenate([np.full(earlier.size, bins[0]), bins])
        return refine(x, starts, bins, self._window, self._scale)

    def _measure(self, track: _Track) -> Echo | None:
        assert self._noise is not None
        near = slice(max(0, track.bin - 1), track.bin + 2)
        noise = float(self._noise[near].mean())
        x, begin = self._samples(track.first, track.last)
        if x.size < _NFFT:
            return None
        # The first and last times it was followed, with some room for how that was averaged.
        room = 2 * _NFFT / NARROW_RATE
        first = (self._origin + track.path[0][0] * _HOP - begin) / NARROW_RATE
        last = (self._origin + track.last * _HOP + _NFFT - begin) / NARROW_RATE
        within = (first - room - _FOLLOW_SPECTRA * HOP_S, last + room)
        peak = track.peak * noise * _BIN_HZ * 1.5
        echo = measure(x, begin / NARROW_RATE, self._path(track, x, begin), noise, peak, within)
        return replace(
            echo,
            disturbed=min(1.0, track.disturbed / max(1, track.last - track.first)),
            line_db=max(0.0, db(noise / float(np.median(self._noise)))),
        )


def _moves(echo: Echo) -> bool:
    """Whether its frequency changed so much that it may have rushed."""
    shifts = [f for _, f in echo.path[: len(echo.path) // 2 + 2]]
    return len(shifts) > 1 and max(shifts) - min(shifts) > 100 and echo.length_s < 20


def _mean_after(path: Path, sweep: Sweep, earlier_s: float) -> float:
    after = path.times > sweep.end_s - earlier_s
    if not after.any():
        return sweep.to_hz
    return float(np.average(path.shifts[after], weights=np.sqrt(path.weights[after])))


def _beginning_with(echo: Echo, echoes: list[Echo]) -> int:
    return sum(abs(e.start_s - echo.start_s) < 0.05 for e in echoes)


def _burst(done: list[tuple[_Track, Echo]]) -> list[tuple[_Track, Echo]]:
    """Those that began within a moment on many frequencies, if there are such."""
    for track, _ in done:
        together = [item for item in done if 0 <= item[0].first - track.first <= _BURST_SPECTRA]
        bins = [item[0].path[0][1] for item in together]
        # A frequency that rushes also begins on many frequencies, but one after the other.
        starts = [item[1].start_s for item in together]
        if len(together) >= _BURST and max(bins) - min(bins) >= _BURST_BINS:
            order = np.corrcoef(starts, bins)[0, 1] if np.ptp(starts) > 0.04 else 0.0
            if abs(order) < 0.7:
                return together
    return []
