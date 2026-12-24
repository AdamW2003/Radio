"""Decode SSTV pictures from audio, line by line.

1. The audio is shifted so that 1700 Hz, the middle of the SSTV tones, is at 0 Hz, and reduced to
   12 kHz complex samples.
2. **VIS code.** For every millisecond, the energy at the tones of the calibration header
   is compared with the total energy. The ratio (0..1, called *coherence* here) doesn't depend on
   the volume and stays near 0 for noise.
3. **Joining late.** Without a VIS code, several sync pulses at exactly the spacing of a mode
   start a picture too. That happens when a satellite rises in the middle of a transmission.
4. **Line sync and slant.** Each sync pulse is located near its expected time. A robust
   straight-line fit through those times gives the phase and the difference between the two
   clocks, which would otherwise make the picture lean. Missing or false pulses hardly matter.
5. A pixel's level is the average frequency over its time: the phase advance across the
   pixel divided by its length. In noise, neighboring pixels are averaged.

When a picture ends, all of it is decoded again with the final fit. A picture whose signal
disappears is kept as far as it was received.

Input is processed in fixed steps of 0.1 s, so results don't depend on how it is chunked.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from radiokit.dsp.mixer import Nco
from radiokit.dsp.resample import Resampler
from radiokit.dsp.types import AnyArray, ComplexArray, Float64Array, FloatArray
from radiokit.sstv.modes import (
    BIT_ONE_HZ,
    BIT_ZERO_HZ,
    BLACK_HZ,
    LEADER_HZ,
    MODES,
    ODD_SEPARATOR_HZ,
    SYNC_HZ,
    VIS_BIT_S,
    WHITE_HZ,
    Image,
    SstvMode,
    ycc_to_rgb,
)

__all__ = ["SstvImage", "SstvReceiver"]

_RATE = 12_000.0
_CENTER_HZ = 1700.0
#: The filter passes 500-2900 Hz.
_CUTOFF_HZ = 1200.0
_STEP_S = 0.1

#: Mistuned tones (from SSB receivers) are found within this range.
_OFFSETS_HZ = np.arange(-100.0, 101.0, 20.0)
_LEADER_PARTS = 9
_VIS_HOP = 12  # 1 ms
_MIN_LEADER, _MIN_VIS, _MIN_VIS_ELEMENT = 0.3, 0.3, 0.1

#: Periods before and after a line whose sync pulses tell how noisy it is.
_NOISE_SPAN = 4
_MAX_BLUR = 8.0

#: Coherence at which a sync pulse counts as found.
_MIN_SYNC = 0.35
#: Sync pulses needed to start without a VIS code: at least this many over this time.
_JOIN_PULSES, _JOIN_S = 4, 1.0
_JOIN_MEAN, _JOIN_MIN = 0.55, 0.35
#: Give up on a picture without sync pulses after this long. Fading comes and goes, but
#: a picture joined late may simply have ended.
_LOST_S, _LOST_LATE_S = 30.0, 10.0


@dataclass
class SstvImage:
    """A received picture.

    Attributes:
        id: Counts pictures, from 1.
        mode: SSTV mode.
        started_s: Time of the first line, in seconds from the start of the audio.
        rgb: The picture, ``height x width x 3``. Parts not received are black.
        lines: Picture lines received, from the top.
        complete: Whether it was received to the end.
        from_vis: Whether it started with a VIS code. If not, reception began mid-picture and
            the first line received is at the top.
        slant_ppm: Clock difference that was corrected, parts per million.
        quality: Average sync coherence, 0..1.
    """

    id: int
    mode: SstvMode
    started_s: float
    from_vis: bool
    rgb: Image = field(repr=False)
    lines: int = 0
    complete: bool = False
    slant_ppm: float = 0.0
    quality: float = 0.0


class _Track:
    """A growing signal addressed by absolute sample number."""

    def __init__(self) -> None:
        self._data: ComplexArray = np.zeros(1 << 17, np.complex64)
        self.start = 0
        self.end = 0

    def append(self, x: ComplexArray) -> None:
        used = self.end - self.start
        if used + x.size > self._data.size:
            grown = np.zeros(2 * max(self._data.size, x.size), np.complex64)
            grown[:used] = self._data[:used]
            self._data = grown
        self._data[used : used + x.size] = x
        self.end += x.size

    def discard_before(self, index: int) -> None:
        drop = min(index, self.end) - self.start
        if drop > self._data.size // 4:  # not every time: this copies
            keep = self._data[drop : self.end - self.start].copy()
            size = 1 << 17
            while size < 2 * keep.size:
                size *= 2
            self._data = np.zeros(size, np.complex64)
            self._data[: keep.size] = keep
            self.start += drop

    def get(self, start: int, stop: int) -> ComplexArray:
        """Samples ``start..stop``; zeros where there is no signal."""
        lo, hi = max(start, self.start), min(stop, self.end)
        if lo == start and hi == stop:
            return self._data[lo - self.start : hi - self.start]
        out: ComplexArray = np.zeros(max(0, stop - start), np.complex64)
        if hi > lo:
            out[lo - start : hi - start] = self._data[lo - self.start : hi - self.start]
        return out


def _sums(x: AnyArray) -> AnyArray:
    """Running sums with a leading 0, so that ``s[b] - s[a]`` is the sum of ``x[a:b]``."""
    out = np.zeros(x.size + 1, np.complex128 if np.iscomplexobj(x) else np.float64)
    np.cumsum(x, out=out[1:])
    return out


def _tone_sums(z: ComplexArray, start: int, freq: float) -> AnyArray:
    """Running sums of ``z`` with ``freq`` shifted to 0 Hz."""
    n = np.arange(start, start + z.size, dtype=np.float64)
    return _sums(z * np.exp(-2j * math.pi * (freq - _CENTER_HZ) / _RATE * n))


def _coherence(tone: AnyArray, power: AnyArray, at: AnyArray, length: int) -> Float64Array:
    """Share of the energy in ``at..at+length`` that belongs to a steady tone, 0..1."""
    energy = length * (power[at + length] - power[at])
    out: Float64Array = np.abs(tone[at + length] - tone[at]) ** 2 / np.maximum(energy, 1e-30)
    return out


@dataclass
class _Vis:
    score: float
    at: int
    offset_hz: float
    code: int
    parity_ok: bool


class _Picture:
    """A picture being received."""

    def __init__(
        self, number: int, mode: SstvMode, start: float, offset_hz: float, from_vis: bool
    ) -> None:
        self.mode = mode
        self.start = start
        self.offset_hz = offset_hz
        self.next = 0  # sync period to receive next
        self.last_good = -1
        self.pulses: list[tuple[int, float, float]] = []  # period, lateness, coherence
        self.late = 0.0  # fitted lateness of the first pulse (samples) ...
        self.slope = 0.0  # ... and its growth per period
        self.image = SstvImage(
            number, mode, 0.0, from_vis, np.zeros((mode.height, mode.width, 3), np.uint8)
        )

    @property
    def period(self) -> float:
        return self.mode.period_s * _RATE

    def time_of(self, k: int) -> float:
        """Sample number at which sync pulse ``k`` begins."""
        return self.start + self.late + k * (self.period + self.slope)

    def blur(self, k: int) -> float:
        """Pixels to average over: 1 for a clean signal, more the weaker it is around line ``k``.

        Averaging over ``n`` pixels divides the noise by ``n``. The factor was chosen by
        minimizing the error of a test card at various noise levels.
        """
        near = [q for i, _, q in self.pulses if abs(i - k) <= _NOISE_SPAN]
        if not near:
            return _MAX_BLUR
        q = float(np.mean(near))
        return min(_MAX_BLUR, 1.0 + 22.0 * math.sqrt(max(0.0, 1.0 - q) / q))

    def fit(self, final: bool = False) -> None:
        """Fit lateness against time, ignoring outliers.

        A weak preference for equal clocks keeps the first few pulses from tilting the line.
        """
        if not self.pulses:
            return
        k, late, weight = (np.array(c, np.float64) for c in zip(*self.pulses, strict=True))
        steady = (0.2e-3 / 1e-3 / self.mode.period_s) ** 2 / 1.0  # pulse jitter / clock spread
        a, b = self.late, self.slope
        tolerance = 2.5e-3 * _RATE
        if np.mean(np.abs(late - a - b * k) < tolerance) < 0.5 or (final and k.size > 8):
            a, b = _theil_sen(k, late, 0.005 * self.period)
        for limit in (tolerance, 1e-3 * _RATE, (0.6e-3 if final else 1e-3) * _RATE):
            use = np.abs(late - a - b * k) < limit
            if not use.any():
                break
            w, x, y = weight[use], k[use], late[use]
            sw, sx, sy = w.sum(), (w * x).sum(), (w * y).sum()
            sxx, sxy = (w * x * x).sum() + steady, (w * x * y).sum()
            det = sw * sxx - sx * sx
            a, b = (sxx * sy - sx * sxy) / det, (sw * sxy - sx * sy) / det
        self.late, self.slope = float(a), float(b)


def _theil_sen(x: Float64Array, y: Float64Array, max_slope: float) -> tuple[float, float]:
    """Line through the medians of all pairwise slopes and of the remaining offsets."""
    i, j = np.triu_indices(x.size, 1)
    slopes = (y[j] - y[i]) / (x[j] - x[i])
    slopes = slopes[np.abs(slopes) <= max_slope]
    slope = float(np.median(slopes)) if slopes.size else 0.0
    return float(np.median(y - slope * x)), slope


class SstvReceiver:
    """Finds and decodes SSTV pictures in a stream of audio.

    Args:
        sample_rate: Rate of the audio (at least 8 kHz).
        mode: Assume this mode instead of trusting VIS codes. Pictures then start at any VIS code
            and at regular sync pulses of that mode.
        on_start: Called with a new :class:`SstvImage` when a picture begins.
        on_lines: Called as ``on_lines(image, first, count)`` when lines have been decoded.
        on_finish: Called with the final image.
        on_discard: Called with an image that turned out to be a false alarm.
        on_unsupported: Called with the VIS code of a mode this receiver doesn't know.
    """

    def __init__(
        self,
        sample_rate: float,
        mode: SstvMode | None = None,
        *,
        on_start: Callable[[SstvImage], Any] | None = None,
        on_lines: Callable[[SstvImage, int, int], Any] | None = None,
        on_finish: Callable[[SstvImage], Any] | None = None,
        on_discard: Callable[[SstvImage], Any] | None = None,
        on_unsupported: Callable[[int, float], Any] | None = None,
    ) -> None:
        if sample_rate < 8000:
            raise ValueError("SSTV needs audio of at least 8 kHz")
        self.sample_rate = float(sample_rate)
        self.mode = mode
        self._on_start = on_start or (lambda _: None)
        self._on_lines = on_lines or (lambda *_: None)
        self._on_finish = on_finish or (lambda _: None)
        self._on_discard = on_discard or (lambda _: None)
        self._on_unsupported = on_unsupported or (lambda *_: None)
        self._step = round(sample_rate * _STEP_S)
        self.reset()

    def reset(self) -> None:
        """Forget everything received; a picture in progress is dropped."""
        self._nco = Nco(-_CENTER_HZ, self.sample_rate)
        self._resampler = Resampler.for_rates(self.sample_rate, _RATE, cutoff_hz=_CUTOFF_HZ)
        self._delay_s = self._resampler.group_delay_in / self.sample_rate
        self._pending: list[FloatArray] = []
        self._pending_size = 0
        self._track = _Track()
        self._picture: _Picture | None = None
        self._count = 0
        self._vis_next = 0
        self._vis_best: _Vis | None = None
        self._join_next = 0
        self._join_best: tuple[float, int, SstvMode] | None = None

    @property
    def image(self) -> SstvImage | None:
        """The picture being received."""
        return self._picture.image if self._picture else None

    def process(self, audio: FloatArray) -> None:
        """Consume audio of any length."""
        self._pending.append(np.asarray(audio, np.float32))
        self._pending_size += audio.size
        if self._pending_size < self._step:
            return
        x = np.concatenate(self._pending)
        whole = x.size - x.size % self._step
        for i in range(0, whole, self._step):
            self._receive(x[i : i + self._step])
        self._pending = [x[whole:]]
        self._pending_size = x.size - whole

    def flush(self) -> None:
        """End of the audio: finish the picture being received."""
        x = np.concatenate([*self._pending, np.zeros(self._step, np.float32)])
        self._pending, self._pending_size = [], 0
        self._receive(x)
        if self._picture is not None:
            self._finish()

    # -- searching -------------------------------------------------------------------------------
    def _receive(self, x: FloatArray) -> None:
        self._track.append(self._resampler.process(self._nco.process(x.astype(np.complex64))))
        self._search_vis()
        if self._picture is None:
            self._search_syncs()
        if self._picture is not None:
            self._receive_lines()
        keep = self._picture.start if self._picture else self._track.end - 6 * _RATE
        self._track.discard_before(int(min(keep, self._vis_next) - _RATE))

    def _search_vis(self) -> None:
        """Look for the VIS code; a candidate is the time at which its start bit begins."""
        part = round(VIS_BIT_S * _RATE)
        before, after = _LEADER_PARTS * part, 10 * part
        first = max(self._vis_next, self._track.start + before)
        first = -(-first // _VIS_HOP) * _VIS_HOP
        at = np.arange(first, self._track.end - after, _VIS_HOP)
        if at.size:
            self._vis_next = int(at[-1]) + _VIS_HOP
            self._score_vis(at, before, after, part)
        best = self._vis_best
        # Its neighbors match almost as well: wait until they are all known, take the best.
        if best is None or self._vis_next < best.at + 1.5 * part:
            return
        self._vis_best = None
        mode = self.mode
        if mode is None:
            if not best.parity_ok:
                return
            mode = next((m for m in MODES.values() if m.vis == best.code), None)
        start = best.at + after
        if mode is None:
            self._on_unsupported(best.code, self._seconds(start))
            return
        if self._picture is not None:
            self._finish()
        self._begin(mode, float(start), best.offset_hz, from_vis=True)

    def _score_vis(self, at: AnyArray, before: int, after: int, part: int) -> None:
        lo = int(at[0]) - before
        z = self._track.get(lo, int(at[-1]) + after)
        power = _sums(np.abs(z).astype(np.float64) ** 2)
        c = at - lo
        for offset in _OFFSETS_HZ:
            leader = _tone_sums(z, lo, LEADER_HZ + offset)
            q = [_coherence(leader, power, c - (i + 1) * part, part) for i in range(_LEADER_PARTS)]
            lead: Float64Array = np.mean(q, axis=0)
            if np.max(lead) < _MIN_LEADER:
                continue
            sync = _tone_sums(z, lo, SYNC_HZ + offset)
            one = _tone_sums(z, lo, BIT_ONE_HZ + offset)
            zero = _tone_sums(z, lo, BIT_ZERO_HZ + offset)
            ones = np.array([_coherence(one, power, c + i * part, part) for i in range(1, 9)])
            zeros = np.array([_coherence(zero, power, c + i * part, part) for i in range(1, 9)])
            elements = np.vstack(
                [
                    _coherence(sync, power, c, part),
                    np.maximum(ones, zeros),
                    _coherence(sync, power, c + 9 * part, part),
                ]
            )
            mean = elements.mean(axis=0)
            ok = (lead > _MIN_LEADER) & (mean > _MIN_VIS) & (elements.min(0) > _MIN_VIS_ELEMENT)
            if not ok.any():
                continue
            score = np.where(ok, lead + mean, 0.0)
            i = int(np.argmax(score))
            if self._vis_best is None or score[i] > self._vis_best.score:
                bits = (ones[:, i] > zeros[:, i]).astype(int)
                code = sum(int(b) << n for n, b in enumerate(bits[:7]))
                parity = int(bits.sum()) % 2 == 0
                self._vis_best = _Vis(float(score[i]), int(at[i]), float(offset), code, parity)

    def _search_syncs(self) -> None:
        """Look for sync pulses at the spacing of a mode."""
        hop = 6
        modes = [self.mode] if self.mode else list(MODES.values())
        reach = {m.name: max(_JOIN_PULSES, math.ceil(_JOIN_S / m.period_s)) for m in modes}
        longest = max(round((reach[m.name] - 1) * m.period_s * _RATE) for m in modes)
        pulse = round(max(m.sync_s for m in modes) * _RATE)
        first = -(-max(self._join_next, self._track.start) // hop) * hop
        at = np.arange(first, self._track.end - pulse, hop)
        if at.size:
            self._join_next = int(at[-1]) + hop
            lo = max(self._track.start, first - longest - hop)
            z = self._track.get(lo, self._track.end)
            power = _sums(np.abs(z).astype(np.float64) ** 2)
            tone = _tone_sums(z, lo, SYNC_HZ)
            for m in modes:
                back = np.rint(np.arange(reach[m.name]) * m.period_s * _RATE).astype(int)
                c = at[at - back[-1] >= lo] - lo
                if not c.size:
                    continue
                q = _coherence(tone, power, c[:, None] - back[None, :], round(m.sync_s * _RATE))
                mean = np.where(q.min(axis=1) > _JOIN_MIN, q.mean(axis=1), 0.0)
                i = int(np.argmax(mean))
                if mean[i] > _JOIN_MEAN and (not self._join_best or mean[i] > self._join_best[0]):
                    self._join_best = (float(mean[i]), int(c[i]) + lo - int(back[-1]), m)
        if self._join_best is None:
            return
        _, start, mode = self._join_best
        newest = start + (reach[mode.name] - 1) * mode.period_s * _RATE
        if self._join_next < newest + 0.03 * _RATE:
            return
        self._join_best = None
        if mode.separator is not None and self._starts_odd(mode, start, reach[mode.name]):
            start += round(mode.period_s * _RATE)
        self._begin(mode, float(start), 0.0, from_vis=False)

    def _starts_odd(self, mode: SstvMode, start: int, periods: int) -> bool:
        """Tell even from odd Robot 36 lines by their separator pulses."""
        assert mode.separator is not None
        begin, length = (round(s * _RATE) for s in mode.separator)
        votes = 0.0
        for k in range(periods):
            lo = start + round(k * mode.period_s * _RATE) + begin
            z = self._track.get(lo, lo + length)
            power = _sums(np.abs(z).astype(np.float64) ** 2)
            even, odd = (
                float(_coherence(_tone_sums(z, lo, f), power, np.array([0]), z.size)[0])
                for f in (BLACK_HZ, ODD_SEPARATOR_HZ)
            )
            votes += (odd - even) * (-1) ** k
        return votes > 0

    # -- receiving a picture ---------------------------------------------------------------------
    def _seconds(self, sample: float) -> float:
        return max(0.0, sample / _RATE - self._delay_s)

    def _begin(self, mode: SstvMode, start: float, offset_hz: float, from_vis: bool) -> None:
        self._count += 1
        p = self._picture = _Picture(self._count, mode, start, offset_hz, from_vis)
        p.image.started_s = self._seconds(start)
        self._join_best = None
        self._on_start(p.image)

    def _receive_lines(self) -> None:
        p = self._picture
        assert p is not None
        mode = p.mode
        pair = 2 // mode.lines_per_sync
        while p.next < mode.periods:
            if self._track.end < p.time_of(p.next + 1) + 0.02 * _RATE:
                return
            self._find_sync(p)
            p.fit()
            p.next += 1
            if p.next % pair == 0:
                self._decode(p, p.next - pair, pair)
                p.image.lines = p.next * mode.lines_per_sync
                self._on_lines(p.image, p.image.lines - 2, 2)
            lost = (p.next - 1 - p.last_good) * mode.period_s
            if lost > (_LOST_S if p.image.from_vis else _LOST_LATE_S):
                break
        self._finish()

    def _find_sync(self, p: _Picture) -> None:
        """Locate the next sync pulse near the time it is expected."""
        length = round(p.mode.sync_s * _RATE)
        missed = p.next - 1 - p.last_good
        reach = round(min(4e-3 + 0.5e-3 * missed, 12e-3) * _RATE)
        expected = p.time_of(p.next)
        lo = round(expected) - reach
        z = self._track.get(lo, lo + 2 * reach + length + 1)
        power = _sums(np.abs(z).astype(np.float64) ** 2)
        tone = _tone_sums(z, lo, SYNC_HZ + p.offset_hz)
        q = _coherence(tone, power, np.arange(2 * reach + 1), length)
        i = int(np.argmax(q))
        if q[i] < _MIN_SYNC or i in (0, q.size - 1):
            return
        left, mid, right = q[i - 1 : i + 2]
        curve = left - 2 * mid + right
        fine = 0.5 * (left - right) / curve if curve < 0 else 0.0
        p.pulses.append((p.next, lo + i + fine - p.start - p.next * p.period, float(mid)))
        p.last_good = p.next

    def _decode(self, p: _Picture, first: int, periods: int) -> None:
        """Turn sync periods into picture lines (one pair of lines at a time)."""
        mode = p.mode
        stretch = 1.0 + p.slope / p.period
        for k in range(first, first + periods, 2 // mode.lines_per_sync):
            y: list[Any] = []
            color: list[Any] = []
            for j in range(2 // mode.lines_per_sync):
                line = p.time_of(k + j)
                lo = math.floor(line)
                z = self._track.get(lo, lo + math.ceil(p.period * stretch) + 8)
                # phase[i] is the phase at sample lo + i; between samples it is interpolated.
                turns = np.angle(z[1:] * np.conj(z[:-1])).astype(np.float64)
                phase = _sums(turns)
                n = np.arange(phase.size)
                blur = p.blur(k + j)
                for scan in mode.scans:
                    width = scan.duration_s / mode.width
                    middle = scan.start_s + (np.arange(mode.width) + 0.5) * width
                    stop = scan.start_s + scan.duration_s
                    begin = np.maximum(middle - 0.5 * blur * width, scan.start_s)
                    end = np.minimum(middle + 0.5 * blur * width, stop)
                    a, b = ((line - lo) + s * _RATE * stretch for s in (begin, end))
                    hz = (np.interp(b, n, phase) - np.interp(a, n, phase)) / (b - a)
                    hz = hz * _RATE / (2 * math.pi) + _CENTER_HZ
                    level = (hz - p.offset_hz - BLACK_HZ) * 255.0 / (WHITE_HZ - BLACK_HZ)
                    (y if scan.channel[0] == "y" else color).append(np.clip(level, 0, 255))
            row = k * mode.lines_per_sync
            for i in range(2):
                ycc = np.stack([y[i], color[0], color[1]], axis=-1)
                p.image.rgb[row + i] = ycc_to_rgb(ycc)

    def _finish(self) -> None:
        p, self._picture = self._picture, None
        assert p is not None
        self._join_next = max(self._join_next, self._track.end)
        image, mode = p.image, p.mode
        good = len(p.pulses)
        if good < 4 or good < 0.25 * (p.last_good + 1):
            self._on_discard(image)
            return
        p.fit(final=True)
        pair = 2 // mode.lines_per_sync
        received = min(p.last_good + 1, p.next)
        received -= received % pair
        self._decode(p, 0, received)
        image.lines = received * mode.lines_per_sync
        image.rgb[image.lines :] = 0
        # The end may be faint: what counts is that the time was reached.
        image.complete = image.from_vis and image.lines >= 0.97 * mode.height
        image.slant_ppm = p.slope / p.period * 1e6
        image.quality = float(np.mean([q for _, _, q in p.pulses]))
        self._on_finish(image)
