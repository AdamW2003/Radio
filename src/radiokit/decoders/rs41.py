"""RS41 decoder: weather balloons near 403 MHz, wherever in the received band they transmit.

Finding and reading frames is in :mod:`radiokit.rs41`. Every frame is reported by itself, about
once per second for each sonde. Temperature and humidity appear after most of a minute, when the
sonde's calibration has been received.
"""

from __future__ import annotations

from typing import Any

from radiokit.decoders.base import Decoder, Detection, register_decoder
from radiokit.dsp.types import ComplexArray
from radiokit.rs41.demod import MIN_SAMPLE_RATE, Frame, FrameFinder
from radiokit.rs41.message import Reader, Report

__all__ = ["Rs41Decoder"]


@register_decoder
class Rs41Decoder(Decoder):
    """Vaisala RS41 radiosondes, all in the received band at the same time.

    Args:
        sample_rate: IQ sample rate. The wider, the more sondes are seen.
        center_freq: What the radio is tuned to.
    """

    name = "rs41"
    description = "Weather balloons (Vaisala RS41): position, altitude, temperature, 400 to 406 MHz"
    default_preset = "rs41"
    min_sample_rate = MIN_SAMPLE_RATE

    def __init__(self, sample_rate: float, center_freq: float = 0.0) -> None:
        super().__init__(sample_rate)
        self._finder = FrameFinder(sample_rate, center_freq)
        self._reader = Reader()

    def reset(self) -> None:
        self._finder.reset()
        self._reader = Reader()

    def skip(self, samples: int) -> None:
        self._finder.skip(samples)

    def process(self, iq: ComplexArray) -> list[Detection]:
        return self._read(self._finder.process(iq))

    def flush(self) -> list[Detection]:
        return self._read(self._finder.flush())

    def _read(self, frames: list[Frame]) -> list[Detection]:
        out = []
        for frame in frames:
            report = self._reader.read(frame.data)
            if report is not None:
                out.append(self._detection(frame, report))
        return out

    def _detection(self, frame: Frame, r: Report) -> Detection:
        fields: dict[str, Any] = {
            "serial": r.serial,
            "type": r.kind,
            "frame": r.frame,
            "encrypted": r.encrypted,
            "time": r.time,
            "time_scale": r.time_scale,
            "latitude": r.latitude,
            "longitude": r.longitude,
            "altitude_m": r.altitude_m,
            "speed_ms": r.speed_ms,
            "track": r.track,
            "climb_ms": r.climb_ms,
            "satellites": r.satellites,
            "temperature_c": r.temperature_c,
            "humidity": r.humidity,
            "pressure_hpa": r.pressure_hpa,
            "battery_v": r.battery_v,
            "descending": r.descending,
            "kill_countdown_s": r.kill_countdown_s,
            "kill_after_s": r.kill_after_s,
            "set_frequency": r.set_frequency,
            "xdata": list(r.xdata),
            "calibration": r.calibration,
            "frequency": frame.freq,
            "signal_db": frame.signal_db,
            "snr_db": frame.snr_db,
            "corrected": frame.corrected,
        }
        time_s = frame.sample_index / self.sample_rate
        return Detection(self.name, frame.sample_index, time_s, _summary(frame, r), fields)


def _summary(frame: Frame, r: Report) -> str:
    parts = [r.serial, r.kind, f"{frame.freq / 1e6:.3f} MHz", f"frame {r.frame}"]
    if r.encrypted:
        parts.append("encrypted, nothing can be read")
    elif r.latitude is None:
        parts.append("no position")
    else:
        parts.append(f"{r.latitude:.5f}, {r.longitude:.5f}")
        parts.append(f"{r.altitude_m:.0f} m")
    if r.climb_ms is not None:
        parts.append(f"{r.climb_ms:+.1f} m/s")
    if r.speed_ms is not None:
        parts.append(f"{r.speed_ms:.0f} m/s" + (f" to {r.track:.0f}°" if r.track else ""))
    if r.temperature_c is not None:
        parts.append(f"{r.temperature_c:.1f} °C")
    if r.humidity is not None:
        parts.append(f"{r.humidity:.0f}% humidity")
    if r.pressure_hpa is not None:
        parts.append(f"{r.pressure_hpa:.1f} hPa")
    if r.battery_v is not None:
        parts.append(f"{r.battery_v:.1f} V")
    parts += [f"XDATA {text}" for text in r.xdata]
    return "  ".join(parts)
