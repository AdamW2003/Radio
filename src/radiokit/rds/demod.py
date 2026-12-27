"""From IQ to the bits of RDS.

RDS is a subcarrier at 57 kHz in what an FM discriminator gives, far above the sound. So everything
that is done for listening (de-emphasis, the filter at 15 kHz, a narrower channel) would remove it,
and this has a channel of its own.

1. The station is filtered out of the band, 100 kHz to each side, and demodulated.
2. 57 kHz is shifted to 0 and the rest removed. That leaves about 20 kS/s, 16 samples per bit.
3. A filter that fits the shape of one bit. A bit is sent as two pulses, one up and one down, so
   there is nothing at 57 kHz itself.
4. **When** to read a bit: where the strength is greatest, and that comes back 1187.5 times per
   second. Its phase is measured around each moment, from before and after it, so a clock that is
   off by 200 ppm needs no correction. The pilot tone isn't needed. Mono stations may have none.
5. **Phase** of the subcarrier: a bit is sent as +1 or -1, so the square of the symbols is the same
   for all. What is left in it is twice the phase, and its frequency error, up to 20 Hz.
6. Nothing says which way round +1 and -1 are. That is why a bit is sent as the difference between
   two symbols, which is the same both ways.

Steps 4 and 5 look at half a second and a fifth of a second, so bits come about that much later.

Reference: NRSC-4 (1998), which contains EN 50067:1998, section 1.
"""

from __future__ import annotations

import math

import numpy as np

from radiokit.demod.base import Channelizer
from radiokit.demod.fm import QuadratureDemod
from radiokit.dsp.filters import FirFilter, design_lowpass
from radiokit.dsp.mixer import Nco
from radiokit.dsp.resample import Decimator, choose_decimation
from radiokit.dsp.types import AnyArray, ComplexArray, Float64Array, FloatArray

__all__ = ["BIT_RATE", "CHANNEL_HZ", "MIN_SAMPLE_RATE", "SUBCARRIER_HZ", "BitReceiver", "symbol"]

SUBCARRIER_HZ = 57e3
BIT_RATE = SUBCARRIER_HZ / 48
#: Width of an FM station with RDS.
CHANNEL_HZ = 200e3
#: The lowest rate a dongle has. It just fits.
MIN_SAMPLE_RATE = 225e3

_MIN_FM_RATE = 240e3
_MIN_RATE = 19e3
#: RDS reaches 2.4 kHz to each side of the subcarrier.
_HALF_WIDTH_HZ = 2.8e3
#: Bits that are worked on at a time, about 54 ms, whatever the blocks are.
_STEP = 64
#: The clock is measured from so many steps before and after the one in the middle.
_AROUND = 4
#: Symbols before and after a step from which the phase is measured.
_MARGIN = 96
_NFFT = 2048
#: The subcarrier can be off by 6 Hz at the transmitter, and by a few Hz because of the dongle.
_MAX_ERROR_HZ = 20.0


def symbol(t: Float64Array) -> Float64Array:
    """The shape of a bit with the value 1, at times in bits from its middle.

    Two opposite pulses half a bit apart, limited to 2375 Hz by the filter in section 1.7 of the
    standard, a quarter of a cosine. Half of the filtering is done here and half at the receiver.
    """

    def pulse(x: Float64Array) -> Float64Array:
        x = 8 * x  # quarters of the time between the two pulses
        near = np.abs(np.abs(x) - 1) < 1e-6
        safe = np.where(near, 0.0, x)
        out = np.cos(np.pi * safe / 2) / (1 - safe**2)
        return np.asarray(np.where(near, math.pi / 4, out))

    return pulse(t + 0.25) - pulse(t - 0.25)


class _Tuner:
    """Shifts a station to 0 Hz and keeps 100 kHz to each side of it.

    It is what a :class:`Channelizer` does, in a third of the time. That matters because it runs
    next to the one for listening. A rough filter with few taps comes first, and the exact one at a
    lower rate.
    """

    _TABLE = 8192

    def __init__(self, sample_rate: float, offset_hz: float) -> None:
        factor = choose_decimation(sample_rate, 2 * _MIN_FM_RATE)
        rate = sample_rate / factor
        self._turn = -2 * math.pi * offset_hz / sample_rate
        self._oscillator = np.exp(1j * self._turn * np.arange(self._TABLE)).astype(np.complex64)
        self._rough: Decimator | None = None
        delay = 0.0
        if factor > 1:
            # Whatever would be folded into the channel is removed, and nothing else.
            edge = CHANNEL_HZ / 2
            taps = design_lowpass(rate / 2, sample_rate, rate - 2 * edge)
            self._rough = Decimator(factor, taps.astype(np.float32))
            delay = self._rough.group_delay_in
        self._exact = Channelizer(rate, 0.0, CHANNEL_HZ, _MIN_FM_RATE)
        if self._exact.decimator is not None:
            delay += factor * self._exact.decimator.group_delay_in
        #: In samples of the input: how late the output is, and how much one of its samples is.
        self.delay = delay
        self.factor = factor * self._exact.factor
        self.output_rate = self._exact.output_rate
        self._phase = 0.0

    def reset(self) -> None:
        self._phase = 0.0
        if self._rough is not None:
            self._rough.reset()
        self._exact.reset()

    def process(self, iq: ComplexArray) -> ComplexArray:
        parts = []
        for i in range(0, iq.size, self._TABLE):
            part = iq[i : i + self._TABLE]
            start = np.complex64(complex(math.cos(self._phase), math.sin(self._phase)))
            parts.append(part * self._oscillator[: part.size] * start)
            self._phase = math.fmod(self._phase + self._turn * part.size, 2 * math.pi)
        x = np.concatenate(parts) if parts else iq
        return self._exact.process(x if self._rough is None else self._rough.process(x))


class BitReceiver:
    """Reads the bits of RDS from the IQ around a station, in blocks of any size.

    Args:
        sample_rate: Of the IQ.
        offset_hz: Position of the station relative to the center of the IQ.

    Raises:
        ValueError: The station isn't completely within the IQ.
    """

    def __init__(self, sample_rate: float, offset_hz: float = 0.0) -> None:
        # (Where it just fits, rounding must not decide.)
        room = sample_rate / 2 - CHANNEL_HZ / 2
        if -1 < room - abs(offset_hz) < 0:
            offset_hz = math.copysign(room, offset_hz)
        if abs(offset_hz) > room:
            raise ValueError(
                f"RDS needs {CHANNEL_HZ / 2e3:g} kHz on each side of the station, and with "
                f"{sample_rate / 1e3:g} kS/s at {offset_hz / 1e3:+.1f} kHz they don't fit"
            )
        self._tuner = _Tuner(sample_rate, offset_hz)
        rate = self._tuner.output_rate
        self._fm = QuadratureDemod(rate, 1.0)  # in Hz
        self._nco = Nco(-SUBCARRIER_HZ, rate)
        factor = choose_decimation(rate, _MIN_RATE)
        self._decimator = Decimator(factor, cutoff_hz=_HALF_WIDTH_HZ, rate_in=rate)
        #: Samples per bit after decimation, and samples of the IQ in one of these.
        self._bit = rate / factor / BIT_RATE
        self._per_sample = self._tuner.factor * factor
        reach = math.ceil(1.5 * self._bit)
        shape = symbol(np.arange(-reach, reach + 1) / self._bit)
        self._matched = FirFilter(shape / np.sum(shape**2))
        self._step = round(_STEP * self._bit)
        self._delay = (
            self._tuner.delay
            + self._tuner.factor * self._decimator.group_delay_in
            + self._per_sample * self._matched.group_delay
        )
        self._start(0)

    def reset(self) -> None:
        """Start a new stream."""
        self._start(0)

    def _start(self, index: int) -> None:
        self._index = index  # of the next sample of the IQ
        self._first = index
        for part in (self._tuner, self._fm, self._nco, self._decimator, self._matched):
            part.reset()
        self._y: AnyArray = np.zeros(0, np.complex128)  # filtered, beginning with sample _y0
        self._y0 = 0
        self._clocks: list[complex] = []  # of each step, beginning with step _clock0
        self._clock0 = 0
        self._next_step = 0  # to be turned into symbols
        self._next_symbol: int | None = None
        self._timing = 0.0  # when bits are in the middle, in bits
        self._symbols: AnyArray = np.zeros(0, np.complex128)
        self._times: Float64Array = np.zeros(0)
        self._done = 0  # how many of these have been turned into bits
        self._phase = 0.0  # of the last symbol that was turned into a bit
        self._last: bool | None = None

    def skip(self, samples: int) -> None:
        """Samples are missing. What comes next has nothing to do with what was before."""
        self._start(self._index + samples)

    def process(self, iq: ComplexArray) -> list[tuple[int, float]]:
        """Bits that are certain now, with their positions in the IQ.

        The result doesn't depend on how the signal is divided into blocks.
        """
        self._index += iq.size
        station = self._tuner.process(iq)
        multiplex: FloatArray = self._fm.process(station)
        rds = self._decimator.process(self._nco.process(multiplex.astype(np.complex64)))
        if rds.size:  # (the filter can't do with nothing)
            self._y = np.concatenate([self._y, self._matched.process(rds)])
        while len(self._y) + self._y0 >= (self._clock0 + len(self._clocks) + 1) * self._step:
            self._measure_clock()
            if self._clock0 + len(self._clocks) > self._next_step + _AROUND:
                self._take_symbols()
        return self._take_bits(_MARGIN)

    def flush(self) -> list[tuple[int, float]]:
        """The stream ends here: the bits that are still waiting for what comes after them."""
        while self._next_step < self._clock0 + len(self._clocks):
            self._take_symbols()
        bits = self._take_bits(0)
        self._start(self._index)
        return bits

    def _measure_clock(self) -> None:
        """How much, and when, the strength changes with the clock of the bits, in one step."""
        first = (self._clock0 + len(self._clocks)) * self._step
        y = self._y[first - self._y0 : first - self._y0 + self._step]
        turns = np.arange(first, first + self._step) / self._bit % 1.0
        power = y.real**2 + y.imag**2
        self._clocks.append(complex(np.dot(power, np.exp(-2j * np.pi * turns))))

    def _take_symbols(self) -> None:
        """Read one step at the middle of each bit."""
        i = self._next_step - self._clock0
        clock = sum(self._clocks[max(0, i - _AROUND) : i + _AROUND + 1])
        timing = -math.atan2(clock.imag, clock.real) / (2 * math.pi)
        # The one closest to the last, so that no bit is read twice or left out.
        self._timing = timing + round(self._timing - timing)
        begin, end = (n * self._step / self._bit for n in (self._next_step, self._next_step + 1))
        if self._next_symbol is None:
            self._next_symbol = math.ceil(begin - self._timing)
        numbers = np.arange(self._next_symbol, math.ceil(end - self._timing))
        if numbers.size:
            self._next_symbol = int(numbers[-1]) + 1
            at = (numbers + self._timing) * self._bit
            known = np.arange(self._y0, self._y0 + len(self._y))
            self._symbols = np.concatenate([self._symbols, np.interp(at, known, self._y)])
            self._times = np.concatenate([self._times, at])
        self._next_step += 1
        # Keep one step before the next, as its first symbol can lie a little earlier.
        keep = (self._next_step - 1) * self._step
        if keep > self._y0:
            self._y = self._y[keep - self._y0 :]
            self._y0 = keep
        old = self._next_step - _AROUND - self._clock0
        if old > 0:
            del self._clocks[:old]
            self._clock0 += old

    def _take_bits(self, wait_for: int) -> list[tuple[int, float]]:
        """Decide on the symbols that have so many others after them."""
        out: list[tuple[int, float]] = []
        while (n := min(_STEP, self._symbols.size - self._done - wait_for)) >= _STEP or (
            wait_for == 0 and n > 0
        ):
            begin = max(0, self._done - _MARGIN)
            phases = self._measure_phase(self._symbols[begin : self._done + _STEP + _MARGIN])
            phases = phases[self._done - begin :][:n]
            # Of the two possible phases, the one that goes on from the last.
            jump = phases[0] - self._phase
            phases = phases - math.pi * round(jump / math.pi)
            self._phase = float(phases[-1])
            some = slice(self._done, self._done + n)
            up = (self._symbols[some] * np.exp(-1j * phases)).real > 0
            before = np.concatenate([[up[0] if self._last is None else self._last], up[:-1]])
            at = self._first + np.maximum(0, self._times[some] * self._per_sample - self._delay)
            bits = list(zip((up != before).astype(int).tolist(), at.tolist(), strict=True))
            out += bits[1:] if self._last is None else bits
            self._last = bool(up[-1])
            self._done += n
            old = self._done - _MARGIN
            if old > 0:
                self._symbols, self._times = self._symbols[old:], self._times[old:]
                self._done -= old
        return out

    @staticmethod
    def _measure_phase(symbols: AnyArray) -> Float64Array:
        """Phase of the subcarrier at each symbol. It could as well be the opposite one."""
        squares = symbols**2
        spectrum = np.fft.fft(squares, _NFFT)
        reach = math.ceil(2 * _MAX_ERROR_HZ / BIT_RATE * _NFFT)
        bins = np.arange(-reach, reach + 1)
        best = int(bins[np.argmax(np.abs(spectrum[bins]))])
        turns = best / _NFFT * np.arange(symbols.size)
        return np.asarray(np.angle(spectrum[best]) / 2 + math.pi * turns)
