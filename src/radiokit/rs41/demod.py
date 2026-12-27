"""Find every RS41 in IQ, wherever in the received band it transmits, and read all of them at once.

Nobody knows beforehand which frequencies are in use, and several sondes can be in the air. A full
demodulator for each possible channel would be too much work, so:

1. One large Fourier transform splits the whole band. For each second, the power over frequency
   shows where something of the right width is transmitted.
2. For each such place, the few parts of the same transform around it are turned back into a signal
   of about 48 kS/s, ten samples per bit. This costs almost nothing.
3. An FM demodulator gives the frequency over time, in which the frame header, always the same, is
   searched for by correlation. It gives the timing and how far the signal is from the middle.
4. That part is filtered more narrowly and demodulated again. The bits are read from it, and
   errors corrected.

A receiver stays at its place for some time after the last sign of the signal, and follows it if
the frequency drifts.

The input is worked on in pieces that begin at fixed places, so the result doesn't depend on how it
is split into blocks.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import scipy.fft
import scipy.ndimage

from radiokit.demod.fm import quadrature_demod
from radiokit.dsp.types import ComplexArray, Float64Array
from radiokit.rs41.encoder import BIT_RATE, DEVIATION_HZ, gfsk_frequency
from radiokit.rs41.framing import (
    HEADER_SENT,
    LONG_FRAME,
    SHORT_FRAME,
    is_long,
    repair,
    scramble,
)

__all__ = ["BAND", "MIN_SAMPLE_RATE", "SAMPLE_RATE", "Frame", "FrameFinder", "Signal"]

#: Where sondes transmit, in Hz.
BAND = (400.15e6, 406e6)
#: As wide as the dongle can receive without losing samples.
SAMPLE_RATE = 2.4e6
MIN_SAMPLE_RATE = 20e3

#: Transforms per second, and how many of them make up a piece.
_HOPS_PER_S = 100
_PIECE_HOPS = 100
#: Width of a receiver, in parts of the transform: about 48 kHz.
_WIDTH = 960
#: Samples that each transform adds to a receiver.
_STEP = _WIDTH // 2

#: A receiver hears everything this far from its middle, and nothing from the second value on.
_PASS_HZ, _STOP_HZ = 5.5e3, 8.5e3
#: Half the width of the filter for reading bits.
_NARROW_HZ = 3.6e3

#: For finding signals: half the width of one, and the least power relative to the noise.
#: That is less than what can be read, so that a sonde just too weak is noticed.
_HALF_WIDTH_HZ = 2.5e3
_MIN_SNR_DB = -1.0
#: Two sondes closer than this can't be told apart.
_APART_HZ = 8e3
#: The noise is what is received in the quietest part of so much of the band.
_FLOOR_HZ = 160e3
_FLOOR_PERCENTILE = 25
#: Lines narrower than this are interference from electronics, or the dongle's DC spike.
_LINE_HZ = 1.4e3
#: Lines that waver get past that. They still have most of their power in so narrow a part: 79% in
#: those of a real antenna near a computer, but 53% at most in sondes, whether weak or strong.
_CORE_HZ, _LINE_SHARE = 1e3, 0.66

#: Receivers at once, and pieces after which one is given up.
_MAX_RECEIVERS = 24
_PATIENCE = 10
#: Frequency error at which a receiver moves.
_DRIFT_HZ = 1e3

_HEADER_BITS = 64
#: Of the preamble, bits that are searched for together with the header.
_SYNC_PREAMBLE = 16
_SYNC_BITS = _SYNC_PREAMBLE + _HEADER_BITS
#: Correlation from which reading is tried, and from which there certainly was a sonde.
_MIN_CORRELATION, _SURE_CORRELATION = 0.5, 0.7
_MAX_OFFSET_HZ = 5e3
#: Bits needed on both sides for the filters.
_MARGIN_BITS = 8
#: Bits from the sync word to the byte that tells the length.
_TYPE_BIT = _SYNC_PREAMBLE + 0x38 * 8


@dataclass(frozen=True)
class Frame:
    """A frame of a sonde.

    Attributes:
        sample_index: Where its header starts in the input.
        data: Without mask, with errors corrected as far as possible.
        corrected: How many bytes were wrong. ``None`` if there were too many. Then only
            blocks whose own checksum is right can be used, and maybe there are none.
        freq: Of the transmitter, in Hz, as the dongle sees it.
        signal_db: Power in dBFS.
        snr_db: Power relative to the noise in the same width.
    """

    sample_index: int
    data: bytes
    corrected: int | None
    freq: float
    signal_db: float
    snr_db: float | None


@dataclass(frozen=True)
class Signal:
    """Something in the band that is as wide as a sonde, at ``freq`` in Hz."""

    freq: float
    snr_db: float


@lru_cache(maxsize=8)
def _sync_word(per_bit: float) -> tuple[Float64Array, float]:
    """Frequency during the sync word, scaled to mean square 1 around its mean.

    Returns it without the mean, and the mean.
    """
    header = np.unpackbits(np.frombuffer(HEADER_SENT, np.uint8), bitorder="little")
    preamble = np.arange(_SYNC_PREAMBLE + 8) % 2
    after = np.zeros(8)
    f = _smooth(gfsk_frequency(np.concatenate([preamble, header, after]), per_bit), per_bit)
    first = round(8 * per_bit)
    word = f[first : first + round(_SYNC_BITS * per_bit)]
    mean = float(word.mean())
    size = float(word.std())
    return (word - mean) / size, mean / size


def _smooth(f: Float64Array, per_bit: float) -> Float64Array:
    """Mean over most of a bit: less noise, and still little of the neighbors."""
    n = max(1, round(0.7 * per_bit)) | 1
    out: Float64Array = np.convolve(f, np.full(n, 1 / n), mode="same")
    return out


class _Receiver:
    """Reads the sonde at one place in the band."""

    def __init__(self, middle: int, spacing: float, seen: int) -> None:
        self.middle = middle  # which part of the transform
        self.seen = seen  # piece in which there was a sign of it
        self.snr_db: float | None = None
        self.line = False  # too narrow for a sonde
        self._spacing = spacing  # Hz between parts
        self.rate = _WIDTH * spacing
        self._per_bit = self.rate / BIT_RATE
        offsets = (np.arange(_WIDTH) - _STEP) * spacing
        fall = np.clip((np.abs(offsets) - _PASS_HZ) / (_STOP_HZ - _PASS_HZ), 0, 1)
        self._shape = np.fft.ifftshift(0.5 + 0.5 * np.cos(np.pi * fall)).astype(np.float32)
        self._margin = math.ceil(_MARGIN_BITS * self._per_bit)
        self._x: ComplexArray = np.zeros(0, np.complex64)
        self._at = 0
        self._free = 0.0

    @property
    def offset_hz(self) -> float:
        return self.middle * self._spacing

    def start(self, at: int) -> None:
        """Begin afresh, with the sample ``at`` of this receiver's rate."""
        # Silence before the start, so that a frame can begin right there.
        self._x = np.zeros(2 * self._margin, np.complex64)
        self._at = at - 2 * self._margin
        self._free = -math.inf  # until then, a frame is being received

    def move(self, middle: int) -> None:
        """Change to another place without losing what is being received."""
        turn = -2j * np.pi * (middle - self.middle) / _WIDTH
        self._x = (self._x * np.exp(turn * np.arange(-self._x.size, 0))).astype(np.complex64)
        self.middle = middle

    def extract(self, parts: ComplexArray, first: int) -> ComplexArray:
        """The signal around the middle, from transforms of which the first has number ``first``."""
        size = parts.shape[1]
        nearby = np.arange(_WIDTH)
        nearby[_STEP:] -= _WIDTH  # in the order of the transform
        inside = np.abs(self.middle + nearby) < size // 2
        y = np.zeros((len(parts), _WIDTH), np.complex64)
        y[:, inside] = parts[:, (self.middle + nearby[inside]) % size] * self._shape[inside]
        z = scipy.fft.ifft(y, axis=1, overwrite_x=True) * (_WIDTH / size)
        if self.middle % 2:
            # Transforms start half a length after each other, which is half a turn for odd parts.
            z *= np.where((first + np.arange(len(parts))) % 2, -1, 1)[:, None]
        # The outer quarters belong to the transforms before and after.
        return np.asarray(z[:, _STEP // 2 : _STEP // 2 + _STEP]).reshape(-1)

    def process(self, new: ComplexArray) -> list[tuple[float, bytes, int | None, float, float]]:
        """Frames, each as where it starts, data, corrected bytes, offset in Hz and power."""
        x = self._x = np.concatenate([self._x, new])
        word, _ = _sync_word(self._per_bit)
        margin, per_bit = self._margin, self._per_bit
        first, last = margin, x.size - word.size - margin
        if last <= first:
            return []
        f = self._frequency(x)
        out = []
        keep = last
        for at, correlation, offset in self._find(f, first, last):
            if self._at + at < self._free:
                continue
            high = self._bits(f, at, offset, _TYPE_BIT, 8)
            if high is None:
                keep = int(at)
                break
            kind = scramble(bytes(0x38) + high)[0x38]
            size = LONG_FRAME if is_long(kind) else SHORT_FRAME
            end = at + (_SYNC_PREAMBLE + size * 8 + _MARGIN_BITS) * per_bit
            if end >= x.size:
                keep = int(at)
                break
            data, corrected, offset = self._read(x, at, offset, size)
            if corrected is None and correlation < _SURE_CORRELATION:
                continue
            start = at + _SYNC_PREAMBLE * per_bit
            part = x[int(start) : int(end)]
            power = float(np.mean(part.real**2 + part.imag**2))
            out.append((self._at + start, data, corrected, offset, power))
            if corrected is not None:
                self._free = self._at + end - _MARGIN_BITS * per_bit
        self._x = x[keep - margin :].copy()
        self._at += keep - margin
        return out

    def _frequency(self, x: ComplexArray) -> Float64Array:
        """In units of the deviation, smoothed."""
        f = quadrature_demod(x, complex(x[0]))[0].astype(np.float64)
        return _smooth(f * self.rate / (2 * np.pi * DEVIATION_HZ), self._per_bit)

    def _find(self, f: Float64Array, first: int, last: int) -> list[tuple[float, float, float]]:
        """Sync words that start from ``first`` to before ``last``: where, how alike, offset."""
        word, bias = _sync_word(self._per_bit)
        n = word.size
        # One more on each side, to recognize a peak.
        part = f[first - 1 : last + n]
        size = scipy.fft.next_fast_len(part.size, real=True)
        product = scipy.fft.irfft(
            scipy.fft.rfft(part, size) * np.conj(scipy.fft.rfft(word, size)), size
        )[: part.size - n + 1]
        sums = np.concatenate([[0.0], np.cumsum(part)])
        squares = np.concatenate([[0.0], np.cumsum(part**2)])
        mean = (sums[n:] - sums[:-n]) / n
        spread = np.sqrt(np.maximum((squares[n:] - squares[:-n]) / n - mean**2, 1e-9))
        strength = product / n
        likeness = strength / spread
        found = []
        for i in np.flatnonzero(likeness[1:-1] > _MIN_CORRELATION) + 1:
            left, here, right = likeness[i - 1 : i + 2]
            # The word has more ones than zeros, or the other way around.
            offset = float(mean[i] - strength[i] * bias) * DEVIATION_HZ
            if here < left or here <= right or abs(offset) > _MAX_OFFSET_HZ:
                continue
            shift = 0.5 * (left - right) / (left - 2 * here + right)
            found.append((first - 1 + int(i) + float(shift), float(here), offset))
        return found

    def _bits(
        self, f: Float64Array, at: float, offset: float, first: int, count: int
    ) -> bytes | None:
        """``count`` bits, starting ``first`` bits after ``at``. ``None`` if that is too far."""
        places = at + (first + 0.5 + np.arange(count)) * self._per_bit - 0.5
        if places[-1] > f.size - 1:
            return None
        high = np.interp(places, np.arange(f.size), f) > offset / DEVIATION_HZ
        return np.packbits(high, bitorder="little").tobytes()

    def _read(
        self, x: ComplexArray, at: float, offset: float, size: int
    ) -> tuple[bytes, int | None, float]:
        """The frame whose sync word is at ``at``: data, corrected bytes and the exact offset."""
        begin = int(at) - self._margin
        bits = _SYNC_BITS - _HEADER_BITS + size * 8 + _MARGIN_BITS
        part = x[begin : int(at + bits * self._per_bit) + 1]
        part = part * np.exp(-2j * np.pi * offset / self.rate * np.arange(part.size))
        parts = scipy.fft.fft(part, scipy.fft.next_fast_len(part.size + self._margin))
        away = np.abs(np.fft.fftfreq(parts.size, 1 / self.rate))
        fall = np.clip((away - _NARROW_HZ + 1e3) / 2e3, 0, 1)
        narrow = scipy.fft.ifft(parts * (0.5 + 0.5 * np.cos(np.pi * fall)))[: part.size]
        f = self._frequency(narrow.astype(np.complex64))
        # With the narrower filter, place and offset can be measured better.
        near = int(at) - begin
        found = self._find(f, max(1, near - 5), near + 7)
        start, _, rest = max(found, key=lambda s: s[1]) if found else (at - begin, 0.0, 0.0)
        data = self._bits(f, start, rest, _SYNC_PREAMBLE, size * 8)
        if data is None:
            return bytes(size), None, offset
        fixed, corrected = repair(scramble(data))
        return fixed, corrected, offset + rest


class FrameFinder:
    """Finds the frames of all sondes in a stream of blocks of any size.

    A frame is reported up to 1.6 seconds after its start (2 if it is a long one). The first one of
    a sonde can be missed.

    Args:
        sample_rate: Of the IQ, at least 20 kS/s.
        center_freq: What the radio is tuned to. Sondes are only searched for where they transmit,
            unless none of that is in the received band (then everywhere).
    """

    def __init__(self, sample_rate: float, center_freq: float = 0.0) -> None:
        if sample_rate < MIN_SAMPLE_RATE:
            raise ValueError(f"RS41 needs at least {MIN_SAMPLE_RATE / 1e3:g} kS/s")
        self.sample_rate, self.center_freq = sample_rate, center_freq
        self._hop = max(1, round(sample_rate / _HOPS_PER_S))
        self._size = 2 * self._hop
        self._spacing = sample_rate / self._size
        # The parts of the transform, in groups of about 200 Hz.
        self._group = max(1, round(200 / self._spacing))
        self._groups = self._size // self._group
        middle = (self._group - 1) / 2 - self._size // 2
        self._places = (np.arange(self._groups) * self._group + middle) * self._spacing
        freqs = center_freq + self._places
        self._searched = (freqs > BAND[0] - 10e3) & (freqs < BAND[1] + 10e3)
        if not self._searched.any():
            self._searched[:] = True
        self.reset()

    def reset(self) -> None:
        """Start a new stream."""
        self._receivers: list[_Receiver] = []
        self.signals: list[Signal] = []
        self._start(0)

    def _start(self, index: int) -> None:
        self._index = index  # of the next sample
        self._first = index  # where this stretch without gaps begins
        self._hops = 0  # done since then
        self._piece = 0
        self._ready: list[Frame] = []  # to be reported with the next block
        self._waiting: ComplexArray = np.zeros(self._hop // 2, np.complex64)
        for r in self._receivers:
            r.start(0)
            r.seen = 0

    def process(self, iq: ComplexArray) -> list[Frame]:
        """Frames that became complete with this block."""
        self._index += iq.size
        x = np.concatenate([self._waiting, iq])
        out, self._ready = self._ready, []
        step = _PIECE_HOPS * self._hop
        at = 0
        while x.size - at >= step + self._hop:
            out += self._work(x[at : at + step + self._hop])
            at += step
        self._waiting = x[at:].copy() if at else x
        return out

    @property
    def pieces(self) -> int:
        """How many pieces of about a second have been worked on, since the last gap."""
        return self._piece

    def flush(self) -> list[Frame]:
        """The stream ends here: look at the last samples, too."""
        index = self._index
        if index == self._first:
            ready, self._ready = self._ready, []
            return ready
        tail = 2 * _PIECE_HOPS * self._hop + self._size
        out = self.process(np.zeros(tail, np.complex64))
        self._start(index)
        return out

    def skip(self, samples: int) -> None:
        """Samples are missing. Nothing is joined across the gap.

        Whole frames from before it are reported with the next block.
        """
        ready = self.flush()
        self._start(self._index + samples)
        self._ready = ready

    def _work(self, x: ComplexArray) -> list[Frame]:
        """One piece, with half a hop more on each side."""
        windows = np.lib.stride_tricks.sliding_window_view(x, self._size)[:: self._hop]
        parts = scipy.fft.fft(windows, axis=1)
        self._look(parts)
        found = []
        for r in self._receivers:
            for at, data, corrected, offset, power in r.process(r.extract(parts, self._hops)):
                r.seen = self._piece
                found.append((at / r.rate, power, r, offset, data, corrected))
        out: list[Frame] = []
        # A strong sonde can also be heard beside its frequency. The strongest is the real one.
        for at_s, power, r, offset, data, corrected in sorted(found, key=lambda f: -f[1]):
            index = self._first + max(0, round(at_s * self.sample_rate))
            if any(
                abs(index - f.sample_index) < 0.002 * self.sample_rate
                and (data == f.data or corrected is None)
                and abs(self.center_freq + r.offset_hz + offset - f.freq) < 3 * _APART_HZ
                for f in out
            ):
                continue
            db = 10 * math.log10(max(power, 1e-20))
            out.append(
                Frame(
                    index,
                    data,
                    corrected,
                    round(self.center_freq + r.offset_hz + offset),
                    round(db, 1),
                    r.snr_db,
                )
            )
            if corrected is not None and abs(offset) > _DRIFT_HZ:
                r.move(r.middle + round(offset / self._spacing))
        self._hops += _PIECE_HOPS
        self._piece += 1
        self._receivers = [r for r in self._receivers if self._piece - r.seen <= _PATIENCE]
        return sorted(out, key=lambda f: f.sample_index)

    def _look(self, parts: ComplexArray) -> None:
        """Find signals in one piece, and start receivers for new ones."""
        half = parts[::2]
        # The same as a Hann window, which keeps strong signals from covering weak ones far away.
        spectrum = half - 0.5 * (np.roll(half, 1, axis=1) + np.roll(half, -1, axis=1))
        power = np.mean(spectrum.real**2 + spectrum.imag**2, axis=0)
        power = np.roll(power, self._size // 2)[: self._groups * self._group]
        coarse = power.reshape(self._groups, self._group).mean(axis=1).astype(np.float64)
        width = self._group * self._spacing

        def count(hz: float) -> int:
            return min(self._groups, max(1, round(hz / width))) | 1

        calm = scipy.ndimage.median_filter(coarse, 2 * count(_LINE_HZ / 2) - 1, mode="nearest")
        level = scipy.ndimage.uniform_filter1d(calm, count(2 * _HALF_WIDTH_HZ), mode="nearest")
        sparse = level[::5]
        floor = scipy.ndimage.percentile_filter(
            sparse, _FLOOR_PERCENTILE, max(1, count(_FLOOR_HZ) // 5) | 1, mode="nearest"
        )
        noise = np.interp(np.arange(level.size), np.arange(sparse.size) * 5, floor)
        noise = np.maximum(noise, 1e-20)
        ratio = level / noise
        near = count(2 * _APART_HZ)
        top = scipy.ndimage.maximum_filter1d(ratio, near, mode="nearest")
        peaks = np.flatnonzero(
            (ratio >= top) & self._searched & (ratio > 1 + 10 ** (_MIN_SNR_DB / 10))
        )
        beside, core = count(5e3), count(_CORE_HZ)

        def is_line(i: int) -> bool:
            around = slice(max(0, i - beside), i + beside + 1)
            excess = np.sort(np.maximum(coarse[around] - noise[around], 0))
            return bool(excess[-core:].sum() > _LINE_SHARE * excess.sum())

        # There can be dozens of lines. They only get the receivers that nothing else needs, in case
        # that a sonde is on the same frequency.
        lines = {i: is_line(i) for i in peaks.tolist()}
        self.signals = []
        for i in sorted(lines, key=lambda i: (lines[i], -ratio[i]))[:_MAX_RECEIVERS]:
            reach = count(4e3)
            around = np.arange(max(0, i - reach), min(self._groups, i + reach + 1))
            excess = np.maximum(calm[around] - noise[around], 0)
            if excess.sum() <= 0:
                continue
            offset = float(np.dot(excess, self._places[around]) / excess.sum())
            snr = round(10 * math.log10(ratio[i] - 1), 1)
            if not lines[i]:
                self.signals.append(Signal(round(self.center_freq + offset), snr))
            known = [r for r in self._receivers if abs(r.offset_hz - offset) < _APART_HZ]
            for r in known:
                r.seen, r.snr_db, r.line = self._piece, snr, lines[i]
            if known:
                continue
            if len(self._receivers) >= _MAX_RECEIVERS:
                spare = [r for r in self._receivers if r.line]
                if lines[i] or not spare:
                    continue
                self._receivers.remove(min(spare, key=lambda r: r.snr_db or 0.0))
            r = _Receiver(round(offset / self._spacing), self._spacing, self._piece)
            r.snr_db, r.line = snr, lines[i]
            r.start(self._hops * _STEP)
            self._receivers.append(r)
