"""Blocks in transit and the worker threads that process them."""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from radiokit.dsp.types import ComplexArray

__all__ = ["BlockWorker", "IqBlock", "Look"]

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Look:
    """Which part of a scan a block belongs to (see :mod:`radiokit.server.scanner`)."""

    #: Counts the looks of one scan.
    number: int
    slice: int
    first: bool
    last: bool


@dataclass(frozen=True)
class IqBlock:
    """One block of IQ with everything a consumer needs to interpret it.

    Attributes:
        samples: The IQ data. Shared between consumers, so it is read-only.
        sample_index: Position of the first sample in the stream, *counting lost samples*. If
            it isn't the previous block's index plus its size, samples are missing in between
            (dropped by the source or skipped by the consumer's own queue).
        center_freq: Frequency the block was acquired at.
        sample_rate: Samples per second.
        epoch: Changes whenever a source is (re)started; streams with different epochs are
            unrelated.
        scanning: Received while scanning a band, so nobody has chosen this frequency.
        look: The look it belongs to, if the scanner uses it.
    """

    samples: ComplexArray
    sample_index: int
    center_freq: float
    sample_rate: float
    epoch: int
    scanning: bool = False
    look: Look | None = None

    @property
    def end_index(self) -> int:
        """Index expected of the next block if nothing is lost."""
        return self.sample_index + self.samples.size


class BlockWorker:
    """A thread with a bounded queue of blocks.

    :meth:`offer` never blocks. When the queue is full the *oldest* block is discarded and
    counted in :attr:`skipped`; the consumer sees the jump in ``sample_index``.
    """

    def __init__(self, name: str, handler: Callable[[IqBlock], None], max_blocks: int) -> None:
        self.name = name
        self.skipped = 0
        self.errors = 0
        self._handler = handler
        self._queue: deque[IqBlock | Callable[[], None]] = deque()
        self._max = max_blocks
        self._cond = threading.Condition()
        self._stopping = False
        self._thread = threading.Thread(target=self._run, name=f"radiokit-{name}", daemon=True)

    def start(self) -> None:
        """Start the thread."""
        self._thread.start()

    def offer(self, block: IqBlock) -> None:
        """Queue a block, discarding the oldest one if the worker is behind."""
        with self._cond:
            if self._stopping:
                return
            if len(self._queue) >= self._max:
                for i, item in enumerate(self._queue):  # calls are never discarded
                    if isinstance(item, IqBlock):
                        del self._queue[i]
                        self.skipped += 1
                        break
            self._queue.append(block)
            self._cond.notify()

    def call(self, fn: Callable[[], None]) -> None:
        """Run ``fn`` on the worker's thread, after the blocks queued so far."""
        with self._cond:
            if not self._stopping:
                self._queue.append(fn)
                self._cond.notify()

    def stop(self, timeout: float = 5.0) -> None:
        """Process what is queued, then end the thread."""
        with self._cond:
            self._stopping = True
            self._cond.notify()
        if self._thread.is_alive():
            self._thread.join(timeout)
            if self._thread.is_alive():
                log.warning("%s worker did not stop within %g s", self.name, timeout)

    def _run(self) -> None:
        while True:
            with self._cond:
                while not self._queue and not self._stopping:
                    self._cond.wait()
                if not self._queue:
                    return
                item = self._queue.popleft()
            try:
                if isinstance(item, IqBlock):
                    self._handler(item)
                else:
                    item()
            except Exception:
                self.errors += 1
                if self.errors == 1:  # don't fill the log at 70 blocks/s
                    log.exception("%s worker failed on a block", self.name)
