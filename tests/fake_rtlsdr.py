"""A stand-in for pyrtlsdr's ``RtlSdr`` so the hardware source can be tested without a dongle."""

from __future__ import annotations

import ctypes
import threading
import time
from typing import Any

import numpy as np

R820T_GAINS = [0.0, 0.9, 1.4, 2.7, 3.7, 7.7, 8.7, 12.5, 14.4, 15.7, 16.6, 19.7, 20.7, 22.9,
               25.4, 28.0, 29.7, 32.8, 33.8, 36.4, 37.2, 38.6, 40.2, 42.1, 43.4, 43.9, 44.5,
               48.0, 49.6]  # fmt: skip


class FakeRtlSdr:
    """Mimics the subset of the pyrtlsdr API used by :class:`RtlSdrSource`.

    The async reader emits a byte counter pattern (0, 1, 2, ... mod 256) so tests can check
    that data arrives complete and in order. ``max_callbacks`` ends the stream (like an
    unplug), ``callback_interval_s`` paces it, ``fail_after`` raises inside the reader.
    """

    def __init__(
        self,
        max_callbacks: int | None = None,
        callback_interval_s: float = 0.0,
        fail_after: int | None = None,
        support_bias_tee: bool = True,
    ) -> None:
        self.max_callbacks = max_callbacks
        self.callback_interval_s = callback_interval_s
        self.fail_after = fail_after
        self.support_bias_tee = support_bias_tee
        self.valid_gains_db = list(R820T_GAINS)
        self.calls: list[tuple[str, Any]] = []
        self.bias_tee = False
        self.closed = False
        self.reading = False
        self.hung = False
        self.cancelled = threading.Event()
        self.callbacks_made = 0
        self.bytes_emitted = 0
        self._gain: Any = "auto"

    # configuration
    def set_sample_rate(self, rate: float) -> None:
        self.calls.append(("sample_rate", rate))

    def set_center_freq(self, freq: float) -> None:
        self.calls.append(("center_freq", freq))

    def set_freq_correction(self, ppm: int) -> None:
        self.calls.append(("ppm", ppm))

    def set_direct_sampling(self, mode: int) -> None:
        self.calls.append(("direct_sampling", mode))

    def set_gain(self, gain: Any) -> None:
        if gain != "auto":
            gain = min(self.valid_gains_db, key=lambda g: abs(g - gain))
        self._gain = gain
        self.calls.append(("gain", gain))

    def get_gain(self) -> float:
        return 0.0 if self._gain == "auto" else float(self._gain)

    def get_gains(self) -> list[int]:
        return [round(10 * g) for g in self.valid_gains_db]

    def get_tuner_type(self) -> int:
        return 5

    def set_bias_tee(self, on: bool) -> None:
        if not self.support_bias_tee:
            raise AttributeError("rtlsdr_set_bias_tee")
        self.bias_tee = bool(on)
        self.calls.append(("bias_tee", bool(on)))

    def close(self) -> None:
        """librtlsdr waits here until reading has ended. If nobody cancels it, that is forever."""
        if self.reading and not self.cancelled.is_set():
            self.hung = True
            self.cancelled.wait()
        self.closed = True

    # data
    def _make(self, nbytes: int) -> Any:
        start = self.bytes_emitted
        arr = ((np.arange(nbytes) + start) % 256).astype(np.uint8)
        self.bytes_emitted += nbytes
        return (ctypes.c_ubyte * nbytes).from_buffer_copy(arr.tobytes())

    def read_bytes(self, nbytes: int) -> Any:
        return self._make(nbytes)

    def read_bytes_async(self, callback: Any, num_bytes: int) -> None:
        self.reading = True
        try:
            self._read(callback, num_bytes)
        finally:
            self.reading = False

    def _read(self, callback: Any, num_bytes: int) -> None:
        while not self.cancelled.is_set():
            if self.max_callbacks is not None and self.callbacks_made >= self.max_callbacks:
                return
            if self.fail_after is not None and self.callbacks_made >= self.fail_after:
                raise OSError(-4, "LIBUSB_ERROR_NO_DEVICE")
            callback(self._make(num_bytes), self)
            self.callbacks_made += 1
            if self.callback_interval_s:
                time.sleep(self.callback_interval_s)

    def cancel_read_async(self) -> None:
        self.cancelled.set()
