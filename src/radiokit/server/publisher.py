"""Tells browsers how something is, when that has changed, but not too often."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

__all__ = ["Publisher"]

log = logging.getLogger(__name__)


class Publisher:
    """Sends the state of a service from a thread of its own, so that nobody waits for it.

    The first change is sent at once. What follows within ``interval_s`` of a message is sent
    together when that time is over. An error is logged, and the next change is sent again.

    Args:
        name: Of the thread.
        state: Returns the message for browsers, or ``None`` if there is none to send now.
        publish: Sends it. Only called if it differs from the last one.
        interval_s: Least time between messages.
        polls: Also look for changes that weren't reported, every ``interval_s``.
    """

    def __init__(
        self,
        name: str,
        state: Callable[[], dict[str, Any] | None],
        publish: Callable[[dict[str, Any]], None],
        interval_s: float,
        *,
        polls: bool = False,
    ) -> None:
        self._state = state
        self._publish = publish
        self._interval_s = interval_s
        self._polls = polls
        self._failing = False
        self._changed = threading.Event()
        self._urgent = threading.Event()  # don't wait for the interval to end
        self._closed = False
        self._thread = threading.Thread(target=self._run, name=f"radiokit-{name}", daemon=True)

    def start(self) -> None:
        """Start the thread."""
        self._thread.start()

    def close(self) -> None:
        """End the thread."""
        self._closed = True
        self.changed(urgent=True)
        if self._thread.is_alive():
            self._thread.join(5)

    def changed(self, *, urgent: bool = False) -> None:
        """The state may have changed. Never blocks.

        ``urgent``: what was sent last is wrong now, so this can't wait.
        """
        if urgent:
            self._urgent.set()
        self._changed.set()

    def _run(self) -> None:
        published: dict[str, Any] | None = None
        allowed = time.monotonic()
        while True:
            self._urgent.wait(max(0, allowed - time.monotonic()))
            self._urgent.clear()
            self._changed.clear()
            if self._closed:
                return
            try:
                state = self._state()
                if state is not None and state != published:
                    self._publish(state)
                    published = state
                    allowed = time.monotonic() + self._interval_s
                self._failing = False
            except Exception:
                if not self._failing:  # (not again every second)
                    log.exception("%s: could not tell browsers what is new", self._thread.name)
                self._failing = True
                allowed = time.monotonic() + self._interval_s
            self._changed.wait(self._interval_s if self._polls else None)
