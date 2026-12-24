"""The scanner in the server: which channels of a band are in use, and how often they were heard.

The engine tunes from slice to slice (see :mod:`radiokit.server.scanplan`) and offers the blocks of
each look here. This thread turns them into a spectrum, finds the signals and counts.

A look lasts a small part of a second and each frequency gets one per sweep, so short transmissions
are missed. What can be said is "heard in 12 of 80 looks", never "in use 15% of the time".

Results are only kept in memory. They are neither logged nor written to files.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import numpy as np

from radiokit.analysis.scanner import ScanSlice, find_signals, scan_slice
from radiokit.dsp.types import ComplexArray, Float64Array
from radiokit.server.config import SourceKind
from radiokit.server.scanplan import (
    DEFAULT_THRESHOLD_DB,
    SCAN_RATE,
    LookBlock,
    ScanPlan,
    assign,
)
from radiokit.server.workers import BlockWorker, IqBlock

__all__ = ["ScanListener", "ScanService", "Scanning"]

#: Blocks waiting (~0.9 s) before some are skipped; the looks they belong to don't count.
_QUEUE = 64
_MAX_CHANNELS = 200
#: Points of the graph. Each is the strongest of the FFT bins it stands for.
_MAX_POINTS = 800
_PUBLISH_INTERVAL_S = 0.5
#: Heard in at least this share of at least this many looks: "always on".
_ALWAYS_SHARE = 0.95
_ALWAYS_LOOKS = 20

#: ``paused``: a pass of the space station has the radio.
Scanning = Literal["scanning", "paused", "stopped"]


class ScanListener(Protocol):
    """Receives what browsers need to know. Called from the service's own thread."""

    def on_scan(self, state: dict[str, Any]) -> None: ...


@dataclass
class _Channel:
    """What is known about a channel that was heard. Times are seconds since 1970."""

    slice: int
    first_heard: float
    heard: int = 0
    last_heard: float = 0.0
    level_db: float = 0.0
    max_db: float = -np.inf
    active: bool = False


class _Results:
    """Everything found in one band."""

    def __init__(self, plan: ScanPlan, source: SourceKind) -> None:
        self.plan = plan
        self.source = source
        n = len(plan.slices)
        self.looks = [0] * n
        self.seen: list[float | None] = [None] * n  # when each slice was last looked at
        self.gaps: deque[float] = deque(maxlen=2 * n)  # between looks at the same slice
        self.channels: dict[int, _Channel] = {}
        self.dropped = False
        band = plan.band
        self.low = min(band.start, plan.slices[0].lower)
        self.high = max(band.stop, plan.slices[-1].upper)
        bins = (self.high - self.low) / (SCAN_RATE / band.shape.nfft)
        self.points = max(2, min(_MAX_POINTS, int(bins)))
        self.level: Float64Array = np.full(self.points, np.nan)
        self.max: Float64Array = np.full(self.points, np.nan)


class ScanService:
    """Owns the results of scanning.

    Args:
        listener: Where they go, at most twice a second.
        clock: Seconds, never going backwards (a hook for tests).
        wall_clock: Seconds since 1970 (likewise).
    """

    def __init__(
        self,
        listener: ScanListener,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._listener = listener
        self._clock = clock
        self._wall = wall_clock
        self._lock = threading.Lock()  # guards everything up to the next comment
        self._status: Scanning = "stopped"
        self._problem: str | None = None
        self._threshold = DEFAULT_THRESHOLD_DB
        self._results: _Results | None = None
        self._time: float | None = None  # of the latest look

        # Only touched by the worker's thread.
        self._worker = BlockWorker("scanner", self._collect, _QUEUE)
        self._parts: list[LookBlock] = []

        self._dirty = threading.Event()
        self._closed = threading.Event()
        self._publisher = threading.Thread(
            target=self._run_publisher, name="radiokit-scanner-list", daemon=True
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

    def begin(self, plan: ScanPlan, source: SourceKind) -> ScanPlan:
        """Get ready for looks at a band. Returns the plan to follow.

        If the results at hand are of the same band and radio, they are continued.
        """
        with self._lock:
            r = self._results
            if r is None or r.plan.band != plan.band or r.source != source:
                self._results = r = _Results(plan, source)
                self._time = None
            self._problem = None
        self._dirty.set()
        return r.plan

    def set_threshold(self, threshold_db: float) -> None:
        """Change the sensitivity, from the next look on."""
        with self._lock:
            self._threshold = threshold_db
        self._dirty.set()

    def set_status(self, status: Scanning) -> None:
        """What the radio is doing."""
        with self._lock:
            if status == self._status:
                return
            self._status = status
            if self._results is not None:
                # The time until it goes on says nothing about how often looks are taken.
                self._results.seen = [None] * len(self._results.seen)
        self._dirty.set()

    def report(self, problem: str) -> None:
        """Scanning has ended by itself, and why."""
        with self._lock:
            self._problem = problem
        self._dirty.set()

    def clear(self) -> None:
        """Forget what was found."""
        with self._lock:
            r = self._results
            if r is not None:
                self._results = _Results(r.plan, r.source) if self._status != "stopped" else None
            self._time = None
        self._dirty.set()

    def offer(self, block: LookBlock) -> None:
        """Queue a part of a look."""
        self._worker.offer(block)

    # -- analysis (worker thread) ----------------------------------------------------------------
    def _collect(self, block: IqBlock) -> None:
        assert isinstance(block, LookBlock)
        if block.part == 0:
            self._parts.clear()
        elif block.part != len(self._parts):
            return  # an earlier part was skipped
        self._parts.append(block)
        if block.part == block.parts - 1:
            samples = np.concatenate([b.samples for b in self._parts])
            self._parts.clear()
            self._look(block, samples)

    def _look(self, block: LookBlock, samples: ComplexArray) -> None:
        plan, band = block.plan, block.plan.band
        s = plan.slices[block.where]
        part = scan_slice(
            samples,
            block.center_freq,
            block.sample_rate,
            s.lower - band.margin_hz - block.center_freq,
            s.upper + band.margin_hz - block.center_freq,
            nfft=band.shape.nfft,
            overlap=0.5,
            floor_percentile=30,  # a city's FM stations fill more than half of the band
        )
        with self._lock:
            threshold = self._threshold
        signals = find_signals(part, threshold_db=threshold, merge_gap_hz=band.shape.merge_gap_hz)
        heard = {k: v for k, v in assign(part, signals, band).items() if s.first <= k < s.end}
        with self._lock:
            r = self._results
            if r is not None and r.plan is plan:
                self._count(r, block.where, part, heard)
        self._dirty.set()

    def _count(  # with the lock held
        self, r: _Results, where: int, part: ScanSlice, heard: dict[int, float]
    ) -> None:
        now, wall = self._clock(), self._wall()
        self._time = wall
        r.looks[where] += 1
        last, r.seen[where] = r.seen[where], now
        if last is not None:
            r.gaps.append(now - last)
        self._draw(r, where, part)

        band = r.plan.band
        for k, c in r.channels.items():
            if c.slice == where and k not in heard:
                c.active = False
                i, j = np.searchsorted(
                    part.freqs, (band.freq(k) - band.spacing / 2, band.freq(k) + band.spacing / 2)
                )
                c.level_db = float(np.max(part.power_db[i:j]))
        for k, level in sorted(heard.items(), key=lambda item: -item[1]):
            if k not in r.channels:
                if len(r.channels) >= _MAX_CHANNELS and not self._make_room(r):
                    continue
                r.channels[k] = _Channel(where, wall)
            c = r.channels[k]
            c.heard += 1
            c.last_heard = wall
            c.active = True
            c.level_db = level
            c.max_db = max(c.max_db, level)

    @staticmethod
    def _make_room(r: _Results) -> bool:
        """Forget the channel heard least, unless all are active."""
        r.dropped = True
        idle = [(c.heard, c.last_heard, k) for k, c in r.channels.items() if not c.active]
        if idle:
            del r.channels[min(idle)[2]]
        return bool(idle)

    @staticmethod
    def _draw(r: _Results, where: int, part: ScanSlice) -> None:
        s = r.plan.slices[where]
        own = (part.freqs >= s.lower) & (part.freqs < s.upper)
        at = ((part.freqs[own] - r.low) / (r.high - r.low) * r.points).astype(np.int64)
        level = np.full(r.points, -np.inf)
        np.maximum.at(level, at.clip(0, r.points - 1), part.power_db[own])
        new = np.isfinite(level)
        r.level[new] = level[new]
        r.max[new] = np.fmax(r.max[new], level[new])

    # -- output (publisher thread) ---------------------------------------------------------------
    def _run_publisher(self) -> None:
        """Send the results when they have changed, at most twice a second."""
        published: dict[str, Any] | None = None
        while not self._closed.is_set():
            self._dirty.clear()
            state = self.state()
            if state != published:
                published = state
                self._listener.on_scan(state)
                self._closed.wait(_PUBLISH_INTERVAL_S)
            self._dirty.wait()

    def state(self) -> dict[str, Any]:
        """The message for browsers."""
        with self._lock:
            r = self._results
            state: dict[str, Any] = {
                "type": "scan",
                "status": self._status,
                "problem": self._problem,
                "threshold_db": self._threshold,
                "time": None if self._time is None else round(self._time, 1),
                "band": None,
                "source": None,
                "continuous": False,
                "looks": 0,
                "look_s": None,
                "revisit_s": None,
                "spectrum": None,
                "channels": [],
                "dropped": False,
            }
            if r is None:
                return state
            return state | {
                "band": r.plan.band.describe(),
                "source": r.source,
                "continuous": r.plan.continuous,
                "looks": min(r.looks),
                "look_s": r.plan.look_s,
                "revisit_s": round(float(np.median(r.gaps)), 2) if r.gaps else None,
                "spectrum": {
                    "low": r.low,
                    "high": r.high,
                    "level": _whole(r.level),
                    "max": _whole(r.max),
                },
                "channels": [self._describe(r, k, r.channels[k]) for k in sorted(r.channels)],
                "dropped": r.dropped,
            }

    def _describe(self, r: _Results, channel: int, c: _Channel) -> dict[str, Any]:
        looks = r.looks[c.slice]
        return {
            "freq": r.plan.band.freq(channel),
            "looks": looks,
            "heard": c.heard,
            "level_db": round(c.level_db, 1),
            "max_db": round(c.max_db, 1),
            "first_heard": round(c.first_heard, 1),
            "last_heard": round(c.last_heard, 1),
            "active": c.active and self._status == "scanning",
            "always_on": looks >= _ALWAYS_LOOKS and c.heard >= _ALWAYS_SHARE * looks,
        }


def _whole(levels: Float64Array) -> list[int | None]:
    """Whole dB; ``None`` where nothing has been received yet."""
    return [None if np.isnan(v) else round(v) for v in levels.tolist()]
