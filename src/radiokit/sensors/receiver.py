"""From samples to messages of sensors, with rtl_433 in between."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

import numpy as np

from radiokit.dsp.convert import to_datatype
from radiokit.dsp.types import ComplexArray
from radiokit.sensors import rtl433
from radiokit.sensors.bands import Band, Channel
from radiokit.sensors.message import Message, parse
from radiokit.sensors.rtl433 import INSTALL_HINT, Rtl433, Rtl433Error

__all__ = ["SensorReceiver"]

log = logging.getLogger(__name__)

#: Seconds to wait before rtl_433 is started again after each failure in a row.
_WAITS_S = (1.0, 5.0, 30.0)
#: After running for so long, a failure counts as the first one again.
_HEALTHY_S = 60.0
#: Lost samples become silence, at most this much. Longer than any pause within a message.
_MAX_SILENCE_S = 0.5


class SensorReceiver:
    """Decodes the sensors in one band. Used by one thread.

    rtl_433 is started with the first samples. If it fails it is started again after a while, a few
    times; :attr:`problem` says what is wrong.

    Args:
        band: What to receive.
        center_freq, sample_rate: Of the samples that follow.
        retry: Start rtl_433 again if it fails. Otherwise the failure is raised.
        clock: Seconds, never going backwards (a hook for tests).
    """

    def __init__(
        self,
        band: Band,
        center_freq: float,
        sample_rate: float,
        *,
        retry: bool = True,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.band = band
        self._channel = Channel(band, center_freq, sample_rate)
        self._sample_rate = sample_rate
        self._retry = retry
        self._clock = clock
        self._program: Rtl433 | None = None
        self._failures = 0
        self._started: float | None = None
        self._try_at = 0.0
        #: Why nothing is decoded at the moment.
        self.problem: str | None = None
        #: No more attempts are made.
        self.gave_up = False
        #: Of rtl_433, once it has been started.
        self.version: str | None = None
        #: Lines that weren't understood, or too long.
        self.malformed = 0

    def process(self, iq: ComplexArray) -> list[Message]:
        """Take the next samples, and return what has been decoded since the last call."""
        # (Also while rtl_433 isn't running, so that the filters go on without a jump.)
        return self._feed(self._channel.process(iq))

    def skip(self, samples: int) -> list[Message]:
        """Samples are missing, or an unknown number of them with 0.

        Silence keeps the two halves of different messages from being taken for one.
        """
        lost_s = samples / self._sample_rate if samples > 0 else _MAX_SILENCE_S
        length = round(min(lost_s, _MAX_SILENCE_S) * self._channel.rate)
        return self._feed(np.zeros(length, np.complex64)) if self._program is not None else []

    def finish(self) -> list[Message]:
        """The stream has ended: return the last messages, and end rtl_433."""
        program, self._program = self._program, None
        return [] if program is None else self._parse(program, program.finish())

    def close(self) -> None:
        """End rtl_433 at once."""
        program, self._program = self._program, None
        if program is not None:
            program.close()

    def _feed(self, iq: ComplexArray) -> list[Message]:
        if self._program is None and not self._start():
            return []
        program = self._program
        assert program is not None
        try:
            program.feed(to_datatype(iq, "ci16_le"))
        except Rtl433Error as exc:
            self._program = None
            program.close()
            self._fail(exc)
            return self._parse(program, program.lines())
        return self._parse(program, program.lines())

    def _start(self) -> bool:
        if self.gave_up or self._clock() < self._try_at:
            return False
        path = rtl433.find()
        try:
            if path is None:
                raise Rtl433Error(f"rtl_433 isn't installed. On Debian and Ubuntu: {INSTALL_HINT}")
            installed = rtl433.examine(path)
            self._program = Rtl433(installed, self.band.freq, self._channel.rate)
        except Rtl433Error as exc:
            self._fail(exc)
            return False
        self._started = self._clock()
        self.version = installed.version
        self.problem = None
        return True

    def _fail(self, exc: Rtl433Error) -> None:
        if not self._retry:
            raise exc
        now = self._clock()
        if self._started is not None and now - self._started > _HEALTHY_S:
            self._failures = 0
        self._started = None
        self.problem = str(exc)
        self.gave_up = self._failures >= len(_WAITS_S)
        if self.gave_up:
            log.warning("%s Gave up after %d attempts.", exc, self._failures + 1)
            return
        self._try_at = now + _WAITS_S[self._failures]
        self._failures += 1
        log.warning("%s It is started again.", exc)

    def _parse(self, program: Rtl433, lines: list[bytes]) -> list[Message]:
        self.malformed += program.oversized
        program.oversized = 0
        found = []
        for line in lines:
            message = parse(line)
            if message is not None:
                found.append(message)
            elif not line.strip().startswith(b"{") and line.strip():
                self.malformed += 1  # (JSON that is left out is no sensor)
        return found
