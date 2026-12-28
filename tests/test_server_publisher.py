"""How often browsers are told what is new."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from radiokit.server.publisher import Publisher


class Bench:
    """A state to change, and what was sent of it when."""

    def __init__(self) -> None:
        self.value: int | None = 0
        self.broken = False
        self.go_on = threading.Event()  # sending waits for this
        self.go_on.set()
        self.sent: list[int] = []
        self.times: list[float] = []
        self.open: list[Publisher] = []

    def state(self) -> dict[str, Any] | None:
        if self.broken:
            raise KeyError("broken")
        return None if self.value is None else {"value": self.value}

    def publish(self, state: dict[str, Any]) -> None:
        self.times.append(time.monotonic())
        self.sent.append(state["value"])
        assert self.go_on.wait(10)

    def start(self, interval_s: float, polls: bool = False) -> Publisher:
        publisher = Publisher("test", self.state, self.publish, interval_s, polls=polls)
        self.open.append(publisher)
        publisher.start()
        self.wait_for(lambda: self.sent == [0])
        return publisher

    @staticmethod
    def wait_for(condition: Callable[[], bool]) -> None:
        deadline = time.monotonic() + 10
        while not condition():
            assert time.monotonic() < deadline, "nothing happened"
            time.sleep(0.002)


@pytest.fixture
def bench() -> Iterator[Bench]:
    bench = Bench()
    yield bench
    for publisher in bench.open:
        publisher.close()
        assert not publisher._thread.is_alive()


def test_changes_that_follow_each_other_are_sent_together(bench: Bench) -> None:
    bench.go_on.clear()  # however long the changes take, the time counts from after them
    publisher = bench.start(0.3)
    for bench.value in range(1, 6):
        publisher.changed()
    bench.go_on.set()
    bench.wait_for(lambda: len(bench.sent) == 2)
    assert bench.sent == [0, 5]
    assert bench.times[1] - bench.times[0] >= 0.29


def test_what_is_urgent_does_not_wait(bench: Bench) -> None:
    publisher = bench.start(60)
    bench.value = 1
    publisher.changed(urgent=True)
    bench.wait_for(lambda: bench.sent == [0, 1])


def test_nothing_is_sent_twice_or_without_a_state(bench: Bench) -> None:
    publisher = bench.start(0.01, polls=True)
    bench.value = None
    publisher.changed()
    time.sleep(0.1)
    bench.value = 0  # as before
    time.sleep(0.1)
    assert bench.sent == [0]
    bench.value = 1  # nobody says so
    bench.wait_for(lambda: bench.sent == [0, 1])


@pytest.mark.parametrize("polls", [False, True])
def test_an_error_does_not_end_it(
    bench: Bench, publisher_errors: list[str], *, polls: bool
) -> None:
    publisher = bench.start(0.01, polls=polls)
    bench.broken = True
    publisher.changed()
    bench.wait_for(lambda: bool(publisher_errors))
    time.sleep(0.1)
    (error,) = publisher_errors  # said once, however often it fails
    assert "radiokit-test" in error and "KeyError" in error
    publisher_errors.clear()

    bench.broken = False
    bench.value = 1
    publisher.changed()
    bench.wait_for(lambda: bench.sent == [0, 1])
    bench.broken = True  # another one is said again
    publisher.changed()
    bench.wait_for(lambda: bool(publisher_errors))
    publisher_errors.clear()
