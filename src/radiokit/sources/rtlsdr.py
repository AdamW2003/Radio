"""Live IQ from an RTL-SDR dongle (RTL-SDR Blog V3).

Acquisition uses librtlsdr's **asynchronous** API (``rtlsdr_read_async`` via pyrtlsdr's
``read_bytes_async``). librtlsdr keeps a ring of USB bulk transfers in flight and calls us back
from its event-loop thread as each one completes. That callback only copies the bytes into a
bounded queue (the *producer*). The generator returned by :meth:`RtlSdrSource.stream` (the
*consumer*) converts ``cu8`` → ``complex64``, applies offset-tuning/DC removal, and yields.

If the consumer falls behind (slow disk, busy CPU) and the queue fills, whole USB blocks are
discarded at the producer. They are counted in :attr:`SampleSource.stats` and attached to the
next delivered block as a :class:`~radiokit.sources.base.DropEvent`, so recorders can annotate
the gap instead of silently splicing. (Overruns inside librtlsdr/libusb itself cannot be
detected from user space; keep the rate ≤ 2.4 MS/s and use a USB 2.0 port without a busy hub.)
"""

from __future__ import annotations

import contextlib
import logging
import math
import queue
import threading
from collections.abc import Callable, Iterator
from typing import Any

import numpy as np

from radiokit.config.models import RadioSettings
from radiokit.device import TUNER_NAMES, check_frequency, check_sample_rate, open_rtlsdr
from radiokit.dsp.convert import cu8_to_cf32
from radiokit.dsp.dc import DcBlocker
from radiokit.dsp.mixer import Nco
from radiokit.dsp.types import ComplexArray
from radiokit.sources.base import SampleSource, SourceInfo

__all__ = ["RtlSdrSource"]

log = logging.getLogger(__name__)

#: librtlsdr wants transfer sizes that are multiples of the 16 KiB URB size.
_URB_BYTES = 16_384
_END = object()


class RtlSdrSource(SampleSource):
    """Stream from an RTL-SDR.

    Args:
        center_freq: Frequency to receive (Hz). The *stream* is always centered here.
        sample_rate: 225-300 kS/s or 0.9-3.2 MS/s (2.4 MS/s max recommended).
        gain: Tuner gain in dB (snapped to the nearest valid step; see
            :attr:`valid_gains_db`) or ``"auto"`` for the tuner's AGC.
        ppm: Frequency correction (V3 TCXO: ~0).
        bias_tee: Power an LNA/active antenna with 4.5 V on the SMA port. Off by default;
            switched off again on :meth:`close`.
        direct_sampling: 0 off, 1 I-branch, 2 Q-branch (V3 HF input, 0.5-28.8 MHz).
        lo_offset_hz: Tune the hardware to ``center_freq + lo_offset_hz`` and shift back
            digitally, so the DC spike lands at ``+lo_offset_hz`` instead of on the signal.
        dc_block: Apply a software DC blocker (removes the spike; also removes any wanted
            carrier sitting exactly at the center).
        device_index: Dongle index (``radio devices``).
        serial: Select by serial number instead of index.
        queue_blocks: Producer/consumer queue depth, in blocks. With 256 Ki-sample blocks at
            2.4 MS/s, 32 blocks ≈ 3.5 s of buffering.
        queue_seconds: Queue depth in seconds of signal instead of blocks. Use this with small
            blocks, where a fixed block count would leave very little buffering.
        read_timeout_s: Raise if no data arrives for this long (device unplugged/hung).
        sdr_factory: Testing hook: callable returning an object with the pyrtlsdr API.
    """

    def __init__(
        self,
        center_freq: float,
        sample_rate: float = 2.4e6,
        gain: float | str = "auto",
        ppm: int = 0,
        bias_tee: bool = False,
        direct_sampling: int = 0,
        lo_offset_hz: float = 0.0,
        dc_block: bool = False,
        device_index: int = 0,
        serial: str | None = None,
        queue_blocks: int = 32,
        queue_seconds: float | None = None,
        read_timeout_s: float = 5.0,
        sdr_factory: Callable[[], Any] | None = None,
    ) -> None:
        super().__init__()
        check_sample_rate(sample_rate)
        if direct_sampling not in (0, 1, 2):
            raise ValueError("direct_sampling must be 0, 1 or 2")
        if lo_offset_hz and abs(lo_offset_hz) >= sample_rate / 2:
            raise ValueError("lo_offset_hz must be well inside ±sample_rate/2")
        self._center_freq = float(center_freq)
        self._acquired_freq = self._center_freq  # what the tuner is set to right now
        self._block_freq = self._center_freq  # what the last yielded block was acquired at
        self._sample_rate = float(sample_rate)
        self.gain = gain
        self.ppm = int(ppm)
        self.bias_tee = bool(bias_tee)
        self.direct_sampling = int(direct_sampling)
        self.lo_offset_hz = float(lo_offset_hz)
        self.dc_block = dc_block
        self.device_index = device_index
        self.serial = serial
        self.queue_blocks = queue_blocks
        self.queue_seconds = queue_seconds
        self.read_timeout_s = read_timeout_s
        self._factory = sdr_factory or (lambda: open_rtlsdr(self.device_index, self.serial))
        self._sdr: Any = None
        self._close_sdr: Callable[[], None] = lambda: None
        self._bias_tee_on = False
        self._streaming = False
        self.valid_gains_db: list[float] = []
        self.actual_gain_db: float | None = None
        self.tuner: str = "unknown"

    @classmethod
    def from_settings(cls, settings: RadioSettings, **kwargs: Any) -> RtlSdrSource:
        """Build from a :class:`~radiokit.config.RadioSettings` (e.g. a preset)."""
        return cls(
            center_freq=settings.center_freq,
            sample_rate=settings.sample_rate,
            gain=settings.gain,
            ppm=settings.ppm,
            bias_tee=settings.bias_tee,
            direct_sampling=settings.direct_sampling,
            lo_offset_hz=settings.lo_offset_hz,
            dc_block=settings.dc_block,
            device_index=settings.device_index,
            serial=settings.serial,
            **kwargs,
        )

    # -- properties --------------------------------------------------------------------------
    @property
    def sample_rate(self) -> float:
        return self._sample_rate

    @property
    def center_freq(self) -> float:
        return self._center_freq

    @property
    def block_center_freq(self) -> float:
        return self._block_freq

    @property
    def hardware_freq(self) -> float:
        """Frequency the tuner is actually set to (``center_freq + lo_offset_hz``)."""
        return self._center_freq + self.lo_offset_hz

    def info(self) -> SourceInfo:
        return SourceInfo(
            sample_rate=self.sample_rate,
            center_freq=self.center_freq,
            native_datatype="cu8",
            hardware=f"RTL-SDR (RTL2832U + {self.tuner})",
            gain_db=self.actual_gain_db,
            extra={
                "gain_mode": "auto" if self.gain == "auto" else "manual",
                "ppm": self.ppm,
                "bias_tee": self.bias_tee,
                "direct_sampling": self.direct_sampling,
                "lo_offset_hz": self.lo_offset_hz,
                "dc_block": self.dc_block,
                "device_index": self.device_index,
                "serial": self.serial,
            },
        )

    # -- lifecycle ---------------------------------------------------------------------------
    def open(self) -> None:
        """Open and configure the dongle. Safe to call twice."""
        if self._sdr is not None:
            return
        check_frequency(self.hardware_freq, self.direct_sampling)
        sdr = self._factory()
        # pyrtlsdr closes the device by itself whenever a setting is refused. While receiving,
        # that never returns: librtlsdr first waits for the reader to end, and nothing tells the
        # reader to. So only close() below closes the device, after the stream has ended.
        self._close_sdr = sdr.close
        sdr.close = lambda: None
        self._sdr = sdr
        try:
            self._configure(sdr)
        except BaseException:
            self.close()
            raise
        super().open()

    def _configure(self, sdr: Any) -> None:
        sdr.set_sample_rate(self._sample_rate)
        if self.ppm:
            # librtlsdr returns an error when "changing" to the current value, so 0 is skipped.
            sdr.set_freq_correction(self.ppm)
        if self.direct_sampling:
            sdr.set_direct_sampling(self.direct_sampling)
        sdr.set_center_freq(self.hardware_freq)
        with contextlib.suppress(Exception):
            self.tuner = TUNER_NAMES.get(int(sdr.get_tuner_type()), "unknown")
        self.valid_gains_db = [float(g) for g in getattr(sdr, "valid_gains_db", [])]
        if self.gain == "auto":
            sdr.set_gain("auto")
            self.actual_gain_db = None
        else:
            sdr.set_gain(float(self.gain))  # pyrtlsdr snaps to the nearest valid step
            self.actual_gain_db = float(sdr.get_gain())
        self._set_bias_tee(self.bias_tee, strict=self.bias_tee)
        log.info(
            "RTL-SDR open: %.6f MHz (hw %.6f), %.3f MS/s, gain %s, bias-tee %s",
            self.center_freq / 1e6,
            self.hardware_freq / 1e6,
            self.sample_rate / 1e6,
            "auto" if self.actual_gain_db is None else f"{self.actual_gain_db} dB",
            "ON" if self._bias_tee_on else "off",
        )

    def _set_bias_tee(self, on: bool, strict: bool) -> None:
        try:
            self._sdr.set_bias_tee(on)
            self._bias_tee_on = on
            if on:
                log.warning("Bias tee ON: 4.5 V on the antenna port")
        except Exception as exc:
            if strict:
                raise RuntimeError(
                    "could not switch the bias tee; it needs the rtl-sdr-blog librtlsdr "
                    f"(see docs/linux-setup.md): {exc}"
                ) from exc
            log.debug("bias tee control unavailable: %s", exc)

    def close(self) -> None:
        """Stop streaming, switch the bias tee off if we enabled it, release the device."""
        sdr, self._sdr = self._sdr, None
        if sdr is not None:
            if self._bias_tee_on:
                try:
                    sdr.set_bias_tee(False)
                    self._bias_tee_on = False
                except Exception as exc:  # pragma: no cover - hardware specific
                    log.warning("could not switch bias tee off: %s", exc)
            with contextlib.suppress(Exception):
                self._close_sdr()
        super().close()

    # -- control -----------------------------------------------------------------------------
    def tune(self, freq_hz: float) -> None:
        """Retune (allowed while streaming; a few ms of samples straddle the change)."""
        self._center_freq = float(freq_hz)
        if self._sdr is not None:
            check_frequency(self.hardware_freq, self.direct_sampling)
            self._sdr.set_center_freq(self.hardware_freq)
        self._acquired_freq = self._center_freq  # blocks from here on carry the new frequency

    def set_gain(self, gain: float | str) -> None:
        """Change gain while open (``"auto"`` or dB)."""
        self.gain = gain
        if self._sdr is not None:
            self._sdr.set_gain(gain if gain == "auto" else float(gain))
            self.actual_gain_db = None if gain == "auto" else float(self._sdr.get_gain())

    def set_ppm(self, ppm: int) -> None:
        """Change the frequency correction while open."""
        ppm = int(ppm)
        if self._sdr is not None and ppm != self.ppm:  # librtlsdr rejects "no change"
            self._sdr.set_freq_correction(ppm)
        self.ppm = ppm

    def set_bias_tee(self, on: bool) -> None:
        """Switch the 4.5 V supply on the antenna port while open.

        Raises:
            RuntimeError: If the installed librtlsdr cannot do it.
        """
        if self._sdr is not None:
            self._set_bias_tee(on, strict=True)
        self.bias_tee = on

    def _processors(self) -> list[Callable[[ComplexArray], ComplexArray]]:
        procs: list[Callable[[ComplexArray], ComplexArray]] = []
        if self.lo_offset_hz:
            # Hardware is at f_c + Δ, so the wanted signal sits at -Δ: shift up by +Δ.
            procs.append(Nco(self.lo_offset_hz, self.sample_rate).process)
        if self.dc_block:
            procs.append(DcBlocker(self.sample_rate, cutoff_hz=50.0).process)
        return procs

    def capture(self, num_samples: int, settle_samples: int = 32_768) -> ComplexArray:
        """Synchronously read ``num_samples`` (after discarding ``settle_samples`` so the PLL
        and the USB pipeline flush old data). Used by the scanner; not while streaming."""
        if self._streaming:
            raise RuntimeError("capture() cannot be used while stream() is active")
        if self._sdr is None:
            self.open()

        def read(n: int) -> np.ndarray:
            nbytes = -(-2 * n // _URB_BYTES) * _URB_BYTES
            buf = self._sdr.read_bytes(nbytes)
            return np.frombuffer(buf, dtype=np.uint8)[: 2 * n].copy()

        if settle_samples:
            read(settle_samples)
        x = cu8_to_cf32(read(num_samples))
        for p in self._processors():
            x = p(x)
        return x

    # -- streaming ---------------------------------------------------------------------------
    def _stream(self, block_size: int) -> Iterator[ComplexArray]:
        if self._sdr is None:
            self.open()
        sdr = self._sdr
        nbytes = -(-2 * block_size // _URB_BYTES) * _URB_BYTES  # round up to whole URBs
        depth = self.queue_blocks
        if self.queue_seconds is not None:
            depth = max(4, math.ceil(self.queue_seconds * self.sample_rate / (nbytes // 2)))
        q: queue.Queue[Any] = queue.Queue(maxsize=depth)
        stop = threading.Event()
        pending = {"samples": 0, "blocks": 0}  # producer-side drop counters

        def on_bytes(values: Any, _ctx: Any) -> None:
            # Runs on librtlsdr's thread. Must be fast and must never raise.
            if stop.is_set():
                return
            data = np.frombuffer(values, dtype=np.uint8).copy()  # buffer is reused by libusb
            try:
                q.put_nowait((data, self._acquired_freq, pending["samples"], pending["blocks"]))
                pending["samples"] = pending["blocks"] = 0
            except queue.Full:
                pending["samples"] += data.size // 2
                pending["blocks"] += 1

        def reader() -> None:
            final: Any = _END
            try:
                sdr.read_bytes_async(on_bytes, nbytes)
            except BaseException as exc:  # device error / unplugged
                final = exc
            # Report drops that happened after the last delivered block, then terminate.
            items: list[Any] = [final]
            if pending["samples"]:
                items.insert(0, (None, 0.0, pending["samples"], pending["blocks"]))
            for item in items:
                while not stop.is_set():  # deliver even if the queue is momentarily full
                    try:
                        q.put(item, timeout=0.1)
                        break
                    except queue.Full:
                        continue

        thread = threading.Thread(target=reader, name="rtlsdr-reader", daemon=True)
        procs = self._processors()
        self._streaming = True
        thread.start()
        try:
            while True:
                try:
                    item = q.get(timeout=self.read_timeout_s)
                except queue.Empty:
                    raise TimeoutError(
                        f"no samples from the RTL-SDR for {self.read_timeout_s} s "
                        "(unplugged? USB power?)"
                    ) from None
                if item is _END:
                    return
                if isinstance(item, BaseException):
                    raise RuntimeError(f"RTL-SDR read failed: {item}") from item
                data, acquired_freq, dropped_samples, dropped_blocks = item
                if dropped_samples:
                    self.stats.record_drop(
                        self.stats.samples_delivered, dropped_samples, dropped_blocks
                    )
                    log.warning(
                        "dropped %d samples (%d blocks): consumer too slow",
                        dropped_samples,
                        dropped_blocks,
                    )
                if data is None:  # trailing drop report, no samples
                    continue
                x = cu8_to_cf32(data)
                for p in procs:
                    x = p(x)
                self._block_freq = acquired_freq
                yield x
        finally:
            stop.set()
            with contextlib.suppress(Exception):
                sdr.cancel_read_async()
            thread.join(timeout=2.0)
            if thread.is_alive():  # pragma: no cover - hardware specific
                log.warning("RTL-SDR reader thread did not stop within 2 s")
            self._streaming = False
