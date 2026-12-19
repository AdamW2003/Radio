"""Example decoder: OOK/ASK pulse detection and PWM/PPM bit slicing (433/868/315 MHz ISM).

Many cheap sensors and remotes (weather stations, doorbells, car keys) use **on-off keying**:
the carrier is simply switched on and off. Data is carried in the *durations*:

* **PWM** (pulse-width): a short pulse is 0, a long pulse is 1 (gaps vary to keep the bit
  period constant).
* **PPM** (pulse-position / gap-width): all pulses are equal, a short gap is 0 and a long gap
  is 1.

Pipeline::

    IQ ─► shift(-offset) ─► channel LPF ─► |x| ─► moving average ─► envelope
    envelope ─► fixed 10 ms frames ─► noise floor (25th percentile, slow to rise)
             ─► hysteresis threshold (floor + min_snr / − hysteresis) ─► on/off runs
    runs ─► packets (end after `reset_gap_us` of silence) ─► width clustering ─► bits

Chunk invariance: the filters carry their state, and the adaptive threshold is updated on
*fixed internal frames* rather than on the caller's blocks. Detections are therefore
identical however the input is split. Latency is at most one frame plus ``reset_gap_us``.

This is deliberately small and readable. For real-world use, see ``rtl_433``, which knows
hundreds of device protocols. A device-specific decoder could subclass this one and
interpret the bits (checksums, field layout).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from radiokit.decoders.base import Decoder, Detection, register_decoder
from radiokit.dsp.filters import FirFilter, design_lowpass
from radiokit.dsp.mixer import Nco
from radiokit.dsp.types import ComplexArray, FloatArray

__all__ = ["OokDecoder", "bits_to_hex", "split_classes"]


def split_classes(values: list[float], min_ratio: float = 1.4) -> tuple[list[float], float | None]:
    """Cluster durations into one or two classes.

    Sorts the values and splits at the largest ratio between neighbours, if that ratio is at
    least ``min_ratio``.

    Returns:
        ``(class_centers, threshold)``: one center and ``None``, or ``[short, long]`` and the
        boundary (geometric mean of the two values either side of the split).
    """
    if not values:
        return [], None
    v = np.sort(np.asarray(values, dtype=np.float64))
    if v.size < 2:
        return [float(v[0])], None
    ratios = v[1:] / np.maximum(v[:-1], 1e-12)
    k = int(np.argmax(ratios))
    if ratios[k] < min_ratio:
        return [float(np.median(v))], None
    thr = math.sqrt(v[k] * v[k + 1])
    return [float(np.median(v[v < thr])), float(np.median(v[v >= thr]))], thr


def bits_to_hex(bits: str) -> str:
    """``"101100111"`` → ``"b38"`` (left-aligned, zero-padded to whole nibbles)."""
    if not bits:
        return ""
    padded = bits + "0" * (-len(bits) % 4)
    return f"{int(padded, 2):0{len(padded) // 4}x}"


@register_decoder
class OokDecoder(Decoder):
    """On-off-keying pulse detector and PWM/PPM bit slicer.

    Args:
        sample_rate: IQ sample rate (≥ 200 kS/s recommended; pulses must span ≥ ~10 samples).
        offset_hz: Signal offset from the stream center (shifted to 0 Hz first).
        bandwidth_hz: Channel filter width; ``None`` = no filtering. Use it to cut the DC spike
            and neighbours when offset tuning (e.g. 200 kHz).
        min_snr_db: Pulse threshold above the noise floor.
        hysteresis_db: The off threshold is this much below the on threshold (avoids chatter).
        smoothing_us: Envelope moving-average length.
        min_pulse_us: Shorter pulses/gaps are glitches and merged away.
        max_pulse_us: Longer "pulses" are a steady carrier, not OOK; such packets are dropped.
        reset_gap_us: Silence that ends a packet.
        min_pulses: Packets with fewer pulses are ignored (noise).
    """

    name = "ook"
    description = "OOK/ASK pulse detector + PWM/PPM bit slicer (ISM sensors, remotes)"
    default_preset = "ism_433"
    min_sample_rate = 50e3

    def __init__(
        self,
        sample_rate: float,
        offset_hz: float = 0.0,
        bandwidth_hz: float | None = None,
        min_snr_db: float = 12.0,
        hysteresis_db: float = 3.0,
        smoothing_us: float = 20.0,
        min_pulse_us: float = 40.0,
        max_pulse_us: float = 100_000.0,
        reset_gap_us: float = 5_000.0,
        min_pulses: int = 8,
    ) -> None:
        super().__init__(sample_rate)
        fs = self.sample_rate
        self.offset_hz = float(offset_hz)
        self.bandwidth_hz = bandwidth_hz
        self.min_snr_db = min_snr_db
        self.hysteresis_db = hysteresis_db
        self.min_pulse = max(1, round(min_pulse_us * 1e-6 * fs))
        self.max_pulse = round(max_pulse_us * 1e-6 * fs)
        self.reset_gap = round(reset_gap_us * 1e-6 * fs)
        self.min_pulses = min_pulses
        self.frame = max(1024, round(0.01 * fs))
        self._smooth_n = max(1, round(smoothing_us * 1e-6 * fs))
        self._channel_taps = None
        if bandwidth_hz is not None and bandwidth_hz < 0.9 * fs:
            self._channel_taps = design_lowpass(
                bandwidth_hz / 2, fs, transition_hz=bandwidth_hz / 4, atten_db=50
            )
        # Total filter delay, so reported positions refer to the input stream.
        self._delay = (self._smooth_n - 1) // 2 + (
            (self._channel_taps.size - 1) // 2 if self._channel_taps is not None else 0
        )
        self.reset()

    # -- state -------------------------------------------------------------------------------
    def reset(self) -> None:
        self._nco = Nco(-self.offset_hz, self.sample_rate)
        self._chan = FirFilter(self._channel_taps) if self._channel_taps is not None else None
        self._smooth = FirFilter(np.full(self._smooth_n, 1.0 / self._smooth_n))
        self._buf = np.zeros(0, dtype=np.float32)  # envelope not yet framed
        self._pos = 0  # global envelope index of _buf[0]
        self._floor: float | None = None  # noise floor (linear amplitude)
        self._level = 0  # current binary level
        self._run_start = 0  # global index where the current run began
        self._pending_gap = 0  # off-time since the last valid pulse
        self._in_packet = False
        self._pkt_start = 0
        self._pulses: list[int] = []
        self._gaps: list[int] = []
        self._pkt_peak = 0.0
        self._pkt_floor = 0.0
        self._out: list[Detection] = []

    # -- streaming ---------------------------------------------------------------------------
    def process(self, iq: ComplexArray) -> list[Detection]:
        x = self._nco.process(iq)
        if self._chan is not None:
            x = self._chan.process(x)
        env: FloatArray = self._smooth.process(np.abs(x).astype(np.float32))
        self._buf = np.concatenate([self._buf, env]) if self._buf.size else env
        while self._buf.size >= self.frame:
            frame, self._buf = self._buf[: self.frame], self._buf[self.frame :]
            self._process_frame(frame)
            self._pos += self.frame
        out, self._out = self._out, []
        return out

    def flush(self) -> list[Detection]:
        if self._buf.size:
            self._process_frame(self._buf)
            self._pos += self._buf.size
            self._buf = self._buf[:0]
        end = self._pos
        if self._level == 1:
            self._end_pulse(self._run_start, end - self._run_start)
        self._finish_packet()
        out, self._out = self._out, []
        return out

    def _process_frame(self, env: FloatArray) -> None:
        # 1) Adaptive noise floor: falls immediately, rises at most 0.25 dB per frame, so a
        #    long transmission can't drag the threshold up and chop itself off.
        est = max(float(np.percentile(env, 25)), 1e-7)
        if self._floor is None or est < self._floor:
            self._floor = est
        else:
            self._floor = min(est, self._floor * 10 ** (0.25 / 20))
        on_thr = self._floor * 10 ** (self.min_snr_db / 20)
        off_thr = on_thr * 10 ** (-self.hysteresis_db / 20)

        # 2) Hysteresis comparator, vectorized: above on_thr → 1, below off_thr → 0, between →
        #    hold the previous value (forward-fill).
        state = np.full(env.size + 1, -1, dtype=np.int8)
        state[0] = self._level
        state[1:][env > on_thr] = 1
        state[1:][env < off_thr] = 0
        idx = np.where(state >= 0, np.arange(state.size), 0)
        np.maximum.accumulate(idx, out=idx)
        level = state[idx][1:]

        # 3) Runs: each change of level ends the current run.
        changes = np.flatnonzero(np.diff(np.concatenate([[self._level], level])))
        for c in changes:
            pos = self._pos + int(c)
            length = pos - self._run_start
            if self._level == 1:
                self._end_pulse(self._run_start, length)
            else:
                self._end_gap(length)
            self._level ^= 1
            self._run_start = pos
        if self._in_packet:
            on = level == 1
            if on.any():
                self._pkt_peak = max(self._pkt_peak, float(env[on].max()))
            # An ongoing silence may already exceed the packet timeout.
            if self._level == 0:
                ongoing = self._pos + env.size - self._run_start
                if self._pending_gap + ongoing > self.reset_gap:
                    self._finish_packet()

    def _end_pulse(self, start: int, width: int) -> None:
        if width < self.min_pulse:
            self._pending_gap += width  # glitch: counts as silence
            return
        if width > self.max_pulse:
            self._discard_packet()  # steady carrier, not OOK
            self._pending_gap = 0
            return
        if not self._in_packet:
            self._in_packet = True
            self._pkt_start = start
            self._pulses, self._gaps = [width], []
            self._pkt_peak = 0.0
            self._pkt_floor = self._floor or 1e-7
        elif self._pending_gap < self.min_pulse:
            self._pulses[-1] += self._pending_gap + width  # dropout inside a pulse
        else:
            self._gaps.append(self._pending_gap)
            self._pulses.append(width)
        self._pending_gap = 0

    def _end_gap(self, length: int) -> None:
        self._pending_gap += length
        if self._in_packet and self._pending_gap > self.reset_gap:
            self._finish_packet()

    def _discard_packet(self) -> None:
        self._in_packet = False
        self._pulses, self._gaps = [], []

    def _finish_packet(self) -> None:
        if not self._in_packet:
            return
        pulses, gaps = self._pulses, self._gaps
        self._discard_packet()
        if len(pulses) < self.min_pulses:
            return
        self._out.append(self._describe(self._pkt_start, pulses, gaps))

    # -- interpretation ----------------------------------------------------------------------
    def _describe(self, start: int, pulses: list[int], gaps: list[int]) -> Detection:
        us = 1e6 / self.sample_rate
        p_us = [p * us for p in pulses]
        g_us = [g * us for g in gaps]
        # Gaps several bit periods long separate repeated rows inside one transmission
        # (many sensors send the same frame 3-10 times with a ~4-10 ms sync gap).
        bit_period = float(np.median(p_us)) + (float(np.median(g_us)) if g_us else 0.0)
        sep = 4.0 * bit_period if g_us else math.inf
        inner = [g for g in g_us if g <= sep]
        p_cls, p_thr = split_classes(p_us)
        g_cls, g_thr = split_classes(inner)

        rows: list[str] = []
        if p_thr is not None:
            modulation = "PWM"
            row = ""
            for i, w in enumerate(p_us):
                row += "1" if w >= p_thr else "0"
                if i < len(g_us) and g_us[i] > sep:
                    rows.append(row)
                    row = ""
            rows.append(row)
        elif g_thr is not None:
            modulation = "PPM"
            row = ""
            for g in g_us:
                if g > sep:
                    rows.append(row)
                    row = ""
                else:
                    row += "1" if g >= g_thr else "0"
            rows.append(row)
        else:
            modulation = "unknown"
        rows = [r for r in rows if r]

        index = max(0, start - self._delay)
        snr = 20 * math.log10(max(self._pkt_peak, 1e-12) / self._pkt_floor)
        duration = (sum(pulses) + sum(gaps)) * us
        fields: dict[str, Any] = {
            "modulation": modulation,
            "pulses": len(pulses),
            "pulse_us": [round(c, 1) for c in p_cls],
            "gap_us": [round(c, 1) for c in g_cls],
            "duration_us": round(duration, 1),
            "snr_db": round(snr, 1),
            "rows": rows,
            "hex": [bits_to_hex(r) for r in rows],
        }
        if modulation == "unknown":
            fields["pulse_widths_us"] = [round(w, 1) for w in p_us]
            fields["gap_widths_us"] = [round(g, 1) for g in g_us]
        bits_txt = " | ".join(f"{r} (0x{bits_to_hex(r)})" for r in rows) or "no bits"
        summary = (
            f"{modulation} {len(pulses)} pulses "
            f"[{'/'.join(f'{c:.0f}' for c in p_cls)} µs], SNR {snr:.0f} dB: {bits_txt}"
        )
        return Detection(self.name, index, index / self.sample_rate, summary, fields)
