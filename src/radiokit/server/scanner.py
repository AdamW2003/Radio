"""The scanner in the server: looks at one slice of a band after the other and counts what it hears.

The work is shared between two threads. :class:`Hopper` belongs to the engine. It only counts
samples: how many to throw away after a retune, how many make a *look*, and when to go on to the
next slice. :class:`ScanService` gets the samples of each look through a bounded queue, calculates
the spectrum on a thread of its own and keeps the results.

**A look** is 55 ms at one slice; in a band that fits into one slice it is 0.1 s, without a pause
in between. "Heard in 12 of 80 looks" is all that can be said: what happened between the looks is
unknown.

Results stay in memory. They are neither stored nor logged here.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Literal, Protocol

import numpy as np

from radiokit.analysis import find_transmissions, slice_spectrum
from radiokit.dsp.spectrum import Spectrum, WelchAccumulator
from radiokit.server.bands import SCAN_RATE, Band, ScanPlan
from radiokit.server.config import SourceKind
from radiokit.server.workers import BlockWorker, IqBlock, Look

__all__ = ["Hopper", "ScanListener", "ScanResults", "ScanService", "Scanning"]

#: Samples thrown away after a retune. Measured with an RTL2832U and R820T at 2.4 MS/s: in
#: 60 retunes, samples were from the old frequency, or the tuner hadn't settled, for up to 14 ms
#: after the first block labeled with the new one.
SETTLE_S = 0.025
_LOOK_S = 0.054
#: Without retuning, longer looks cost nothing.
_LOOK_CONTINUOUS_S = 0.1
#: Blocks waiting (~0.45 s) before some are skipped. A look that isn't complete doesn't count.
_QUEUE = 32
_MAX_CHANNELS = 300
#: Points of the graph: about one per pixel.
_MAX_COLUMNS = 1000
_PUBLISH_INTERVAL_S = 0.5
#: "Always on" means heard in this share of at least this many looks.
_ALWAYS_SHARE = 0.95
_ALWAYS_LOOKS = 20

#: ``paused``: a pass of the space station has the radio.
Scanning = Literal["scanning", "paused", "stopped"]


class Hopper:
    """Decides which blocks are used, and when to retune. Used by the engine for every block."""

    def __init__(self, plan: ScanPlan, sample_rate: float = SCAN_RATE) -> None:
        self.plan = plan
        self._look_samples = sample_rate * (_LOOK_CONTINUOUS_S if plan.continuous else _LOOK_S)
        self._settle_samples = sample_rate * SETTLE_S
        self._slice = 0
        self._number = 0
        self._discarded = 0
        self._used = 0

    @property
    def target(self) -> float:
        """Where the tuner should be."""
        return self.plan.slices[self._slice].center_hz

    def take(self, block: IqBlock) -> tuple[IqBlock | None, bool]:
        """Sort a block.

        Returns:
            The block, marked with the look it belongs to, or ``None`` if it has to be thrown away;
            and whether the source has to be tuned to the new :attr:`target`.
        """
        if block.center_freq != self.target:
            return None, False  # was waiting in the source's queue
        if self._discarded < self._settle_samples:
            # Labeled with the new frequency, but some of it is older.
            self._discarded += block.samples.size
            return None, False
        first = self._used == 0
        self._used += block.samples.size
        last = self._used >= self._look_samples
        marked = replace(block, look=Look(self._number, self._slice, first, last))
        if not last:
            return marked, False
        self._number += 1
        self._used = 0
        if self.plan.continuous:
            return marked, False
        self._slice = (self._slice + 1) % len(self.plan.slices)
        self._discarded = 0
        return marked, True


@dataclass
class _Channel:
    """What is known about one channel. Times are from the service's clock."""

    freq: float
    slice: int
    first: float
    last: float
    heard: int = 0
    level_db: float = -np.inf
    peak_db: float = -np.inf
    active: bool = False


class ScanResults:
    """Counts and levels for one band."""

    def __init__(self, plan: ScanPlan, max_channels: int = _MAX_CHANNELS) -> None:
        self.plan = plan
        self.looks = [0] * len(plan.slices)
        self.channels: dict[int, _Channel] = {}
        self._max = max_channels
        band = plan.band
        bins = (band.stop_hz - band.start_hz) / (SCAN_RATE / band.nfft)
        self.columns = max(1, min(_MAX_COLUMNS, int(bins)))
        self.now_db = np.full(self.columns, np.nan)
        self.peak_db = np.full(self.columns, np.nan)

    @property
    def total_looks(self) -> int:
        """Looks at the slice seen most often: how often the whole band was swept, or nearly."""
        return max(self.looks)

    def add(self, spectrum: Spectrum, index: int, threshold_db: float, now: float) -> None:
        """Take in one look at slice ``index``."""
        band, piece = self.plan.band, self.plan.slices[index]
        part = slice_spectrum(
            spectrum, piece.center_hz, self.plan.width_hz, floor_quantile=band.floor_quantile
        )
        self.looks[index] += 1
        heard: dict[int, float] = {}
        for t in find_transmissions(
            part.freqs,
            part.power_db,
            part.noise_floor_db,
            threshold_db=threshold_db,
            merge_gap_hz=band.merge_gap_hz,
            spacing_hz=band.spacing_hz,
        ):
            number = self._channel_at(t.freq_hz)
            freq = band.carrier(number)
            # The margins belong to the neighboring slices, or not to the band at all.
            if not piece.lower_hz <= freq < piece.upper_hz:
                continue
            if not band.start_hz - 1 <= freq <= band.stop_hz + 1:
                continue
            heard.setdefault(number, t.peak_db)
            if number not in self.channels:
                self.channels[number] = _Channel(freq, index, now, now)
        for number, channel in self.channels.items():
            if channel.slice != index:
                continue
            channel.active = number in heard
            if channel.active:
                channel.level_db = heard[number]
                channel.heard += 1
                channel.last = now
            else:
                a, b = np.searchsorted(
                    part.freqs,
                    (channel.freq - band.spacing_hz / 3, channel.freq + band.spacing_hz / 3),
                )
                channel.level_db = float(np.max(part.power_db[a:b]))
            channel.peak_db = max(channel.peak_db, channel.level_db)
        while len(self.channels) > self._max:
            least = min(
                self.channels, key=lambda n: (self.channels[n].heard, self.channels[n].last)
            )
            del self.channels[least]
        self._draw(part.freqs, part.power_db, index)

    def _channel_at(self, freq: float) -> int:
        """Number of the channel that a transmission belongs to.

        Where the grid is finer than the channels, the measured frequency may be off by a step or
        two, so a channel already in the list is preferred.
        """
        band = self.plan.band
        if band.raster_hz < band.spacing_hz:
            near = min(self.channels.items(), key=lambda c: abs(c[1].freq - freq), default=None)
            if near is not None and abs(near[1].freq - freq) < band.spacing_hz / 2:
                return near[0]
        return band.channel(freq)

    def _draw(self, freqs: np.ndarray, power_db: np.ndarray, index: int) -> None:
        band, piece = self.plan.band, self.plan.slices[index]
        use = (freqs >= max(piece.lower_hz, band.start_hz)) & (
            freqs < min(piece.upper_hz, band.stop_hz)
        )
        width = (band.stop_hz - band.start_hz) / self.columns
        column = np.minimum(((freqs[use] - band.start_hz) / width).astype(int), self.columns - 1)
        touched, starts = np.unique(column, return_index=True)
        level = np.maximum.reduceat(power_db[use], starts)
        self.now_db[touched] = level
        self.peak_db[touched] = np.fmax(self.peak_db[touched], level)


class ScanListener(Protocol):
    """Receives what browsers need to know. Called from the service's own thread."""

    def on_scan(self, state: dict[str, Any]) -> None: ...


class ScanService:
    """Turns looks into results.

    Args:
        listener: Where the results go, at most twice a second.
        clock: Seconds, never going backwards (a hook for tests).
    """

    def __init__(self, listener: ScanListener, clock: Callable[[], float] = time.monotonic) -> None:
        self._listener = listener
        self._clock = clock
        self._lock = threading.Lock()  # guards everything up to the next comment
        self._status: Scanning = "stopped"
        self._problem: str | None = None
        self._results: ScanResults | None = None
        self._source: SourceKind | None = None  # of the results
        self._threshold_db = 10.0
        self._as_of: float | None = None  # when the results were last right
        self._updated: float | None = None  # the same as time of day
        self._seen: list[float | None] = []  # when each slice was last looked at
        self._intervals: deque[float] = deque()

        # Only touched by the worker's thread.
        self._worker = BlockWorker("scanner", self._process, _QUEUE)
        self._welch: WelchAccumulator | None = None
        self._part: tuple[int, int, int] | None = None  # epoch, look, next sample
        self._incomplete = False

        self._dirty = threading.Event()
        self._closed = threading.Event()
        self._publisher = threading.Thread(
            target=self._run_publisher, name="radiokit-scan-list", daemon=True
        )

    # -- called by the engine; never blocks ------------------------------------------------------
    def launch(self) -> None:
        """Start the threads."""
        self._worker.start()
        self._publisher.start()

    def close(self) -> None:
        """End the threads."""
        self._worker.stop()
        self._closed.set()
        self._dirty.set()
        if self._publisher.is_alive():
            self._publisher.join(5)

    def begin(self, plan: ScanPlan, source: SourceKind) -> None:
        """Looks follow. Results are continued if they are from the same band and source."""

        def change() -> None:
            self._part = None
            with self._lock:
                old = self._results
                if old is None or (old.plan, self._source) != (plan, source):
                    self._results, self._source = ScanResults(plan), source
                    self._as_of = self._updated = None
                self._seen = [None] * len(plan.slices)
                self._intervals = deque(maxlen=max(4, 2 * len(plan.slices)))
            self._dirty.set()

        self._worker.call(change)

    def offer(self, block: IqBlock) -> None:
        """Queue a block that belongs to a look."""
        self._worker.offer(block)

    def set_threshold(self, threshold_db: float) -> None:
        """Change the sensitivity for the looks to come."""
        with self._lock:
            self._threshold_db = threshold_db
        self._dirty.set()

    def set_status(self, status: Scanning) -> None:
        """What the radio is doing."""
        with self._lock:
            if status == self._status:
                return
            self._status = status
            if status == "scanning":
                self._problem = None
        self._dirty.set()

    def set_problem(self, text: str) -> None:
        """Why scanning ended by itself. Shown until it starts again."""
        with self._lock:
            self._problem = text
        self._dirty.set()

    def clear(self) -> None:
        """Forget all results, but not the band."""

        def change() -> None:
            with self._lock:
                if self._results is not None:
                    self._results = ScanResults(self._results.plan)
                    self._as_of = self._updated = None
            self._dirty.set()

        self._worker.call(change)

    @property
    def band(self) -> Band | None:
        """The band that the results are from."""
        with self._lock:
            return None if self._results is None else self._results.plan.band

    # -- looking (worker thread) -----------------------------------------------------------------
    def _process(self, block: IqBlock) -> None:
        look, results = block.look, self._results
        if look is None or results is None:
            return
        # The first block of a look has no predecessor; any other must follow on it directly.
        this = (block.epoch, look.number, block.sample_index)
        if self._part is None or self._part[:2] != this[:2]:
            self._welch = WelchAccumulator(block.sample_rate, results.plan.band.nfft, overlap=0.0)
            self._incomplete = not look.first
        elif self._part != this:
            self._incomplete = True
        self._part = (block.epoch, look.number, block.end_index)
        assert self._welch is not None
        self._welch.add(block.samples)
        if not look.last or self._incomplete:
            return
        spectrum = self._welch.result()
        now = self._clock()
        with self._lock:
            results.add(spectrum, look.slice, self._threshold_db, now)
            before, self._seen[look.slice] = self._seen[look.slice], now
            if before is not None:
                self._intervals.append(now - before)
            self._as_of, self._updated = now, time.time()
        self._dirty.set()

    # -- output (publisher thread) ---------------------------------------------------------------
    def _run_publisher(self) -> None:
        """Send the results when they have changed, but at most twice a second."""
        published: dict[str, Any] | None = None
        while True:
            self._dirty.clear()
            state = self.state()
            if state != published:
                published = state
                self._listener.on_scan(state)
            if self._closed.wait(_PUBLISH_INTERVAL_S):
                return
            self._dirty.wait()
            if self._closed.is_set():
                return

    def state(self) -> dict[str, Any]:
        """The message for browsers."""
        with self._lock:
            r = self._results
            return {
                "type": "scan",
                "status": self._status,
                "problem": self._problem,
                "source": self._source,
                "threshold_db": self._threshold_db,
                "time": None if self._updated is None else round(self._updated, 1),
                "interval_s": (
                    round(sum(self._intervals) / len(self._intervals), 2)
                    if self._intervals
                    else None
                ),
                "band": None if r is None else self._describe_band(r),
                "looks": 0 if r is None else r.total_looks,
                "channels": [] if r is None else self._describe_channels(r),
                "spectrum": None if r is None else _describe_spectrum(r),
            }

    def _describe_band(self, r: ScanResults) -> dict[str, Any]:
        b = r.plan.band
        return {
            "id": b.id,
            "label": b.label,
            "start_hz": b.start_hz,
            "stop_hz": b.stop_hz,
            "mode": b.mode,
            "bandwidth_hz": b.bandwidth_hz,
            "step_hz": b.step_hz,
            "continuous": r.plan.continuous,
        }

    def _describe_channels(self, r: ScanResults) -> list[dict[str, Any]]:
        as_of = self._as_of or 0.0
        out = []
        for number in sorted(r.channels):
            c = r.channels[number]
            looks = r.looks[c.slice]
            out.append(
                {
                    "freq": round(c.freq),
                    "looks": looks,
                    "heard": c.heard,
                    "level_db": round(c.level_db, 1),
                    "peak_db": round(c.peak_db, 1),
                    "first_s": round(max(0.0, as_of - c.first), 1),
                    "last_s": round(max(0.0, as_of - c.last), 1),
                    "active": c.active,
                    "always": looks >= _ALWAYS_LOOKS and c.heard >= _ALWAYS_SHARE * looks,
                }
            )
        return out


def _describe_spectrum(r: ScanResults) -> dict[str, Any]:
    def levels(db: np.ndarray) -> list[int | None]:
        return [None if np.isnan(v) else round(v) for v in db.tolist()]

    return {"now": levels(r.now_db), "peak": levels(r.peak_db)}
