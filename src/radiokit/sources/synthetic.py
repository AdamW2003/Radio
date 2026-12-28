"""Synthetic signal source: a "virtual radio" for tests, demos and development without hardware.

Emitters are placed at **absolute** RF frequencies. Tuning the source to ``center_freq``
shows each emitter at baseband offset ``freq - center_freq`` if it falls inside ``±fs/2``.
Every emitter is a closed-form function of the global sample index, so output is seamless
across blocks and identical however it is chunked.

Example:
    >>> src = SyntheticSource(sample_rate=1.024e6, center_freq=100e6,
    ...                       emitters=[FmTone(100.1e6, audio_hz=1000)], noise_dbfs=-50)
    >>> block = next(src.stream(4096))
"""

from __future__ import annotations

import math
import time
from collections.abc import Iterator, Sequence

import numpy as np

from radiokit.config.models import RadioSettings
from radiokit.dsp.convert import cf32_to_cu8, cu8_to_cf32
from radiokit.dsp.types import ComplexArray
from radiokit.sources.base import SampleSource, SourceInfo
from radiokit.sources.simulated.aircraft import AdsbTraffic, SimulatedAircraft, aircraft
from radiokit.sources.simulated.balloons import SimulatedSonde, SondeTraffic, sondes
from radiokit.sources.simulated.emitters import (
    AmTone,
    Emitter,
    FmTone,
    Intermittent,
    OokPwm,
    QpskNoise,
    Tone,
)
from radiokit.sources.simulated.packets import PacketTraffic, packets
from radiokit.sources.simulated.sensors import (
    SensorTraffic,
    SimulatedThermometer,
    SimulatedTyre,
    sensors,
)
from radiokit.sources.simulated.ships import AisStation, AisTraffic, SimulatedShip, ais_stations
from radiokit.sources.simulated.stations import (
    FmStation,
    SstvStation,
    airband_stations,
    fm_stations,
)

__all__ = [
    "AdsbTraffic",
    "AisStation",
    "AisTraffic",
    "AmTone",
    "Emitter",
    "FmStation",
    "FmTone",
    "Intermittent",
    "OokPwm",
    "PacketTraffic",
    "QpskNoise",
    "SensorTraffic",
    "SimulatedAircraft",
    "SimulatedShip",
    "SimulatedSonde",
    "SimulatedThermometer",
    "SimulatedTyre",
    "SondeTraffic",
    "SstvStation",
    "SyntheticSource",
    "Tone",
    "default_scene",
    "simulated_radio",
]


class SyntheticSource(SampleSource):
    """Generates complex baseband from :class:`Emitter` objects plus Gaussian noise.

    Args:
        sample_rate: Output sample rate (Hz).
        center_freq: Initial tuning (Hz).
        emitters: Transmitters in the virtual world.
        noise_dbfs: Total complex noise power in dBFS (``None`` for no noise).
        num_samples: Stop after this many samples (``None`` = endless).
        seed: Seed for the noise generator (deterministic output).
        realtime: Throttle to wall-clock rate (as if live).
        emulate_rtlsdr: Add a DC spike and quantize to ``cu8`` like the real dongle.
        dc_offset: DC offset added when ``emulate_rtlsdr`` is set.
        lo_offset_hz: Emulate offset tuning like :class:`~radiokit.sources.RtlSdrSource`: the
            virtual tuner sits at ``center_freq + lo_offset_hz`` (where the DC spike appears)
            and the stream is shifted back so ``center_freq`` is at 0 Hz.
    """

    def __init__(
        self,
        sample_rate: float = 2.4e6,
        center_freq: float = 100e6,
        emitters: Sequence[Emitter] = (),
        noise_dbfs: float | None = -50.0,
        num_samples: int | None = None,
        seed: int = 0,
        realtime: bool = False,
        emulate_rtlsdr: bool = False,
        dc_offset: complex = 0.01 + 0.006j,
        lo_offset_hz: float = 0.0,
    ) -> None:
        super().__init__()
        self._sample_rate = float(sample_rate)
        self._center_freq = float(center_freq)
        self.emitters = list(emitters)
        self.noise_dbfs = noise_dbfs
        self.num_samples = num_samples
        self.seed = seed
        self.realtime = realtime
        self.emulate_rtlsdr = emulate_rtlsdr
        self.dc_offset = dc_offset
        self.lo_offset_hz = float(lo_offset_hz)
        self._reset_time()

    def _reset_time(self) -> None:
        self._n = 0  # global sample index of the next sample
        self._rng = np.random.default_rng(self.seed)

    @property
    def sample_rate(self) -> float:
        return self._sample_rate

    @property
    def center_freq(self) -> float:
        return self._center_freq

    def info(self) -> SourceInfo:
        return SourceInfo(
            sample_rate=self.sample_rate,
            center_freq=self.center_freq,
            native_datatype="cu8" if self.emulate_rtlsdr else "cf32_le",
            hardware="radiokit SyntheticSource"
            + (" (emulating RTL-SDR cu8)" if self.emulate_rtlsdr else ""),
            extra={
                "synthetic": True,
                "noise_dbfs": self.noise_dbfs,
                "lo_offset_hz": self.lo_offset_hz,
            },
        )

    def tune(self, freq_hz: float) -> None:
        """Retune; emitters' phases continue (time keeps running)."""
        self._center_freq = float(freq_hz)

    def generate(self, n: int) -> ComplexArray:
        """Produce the next ``n`` samples (advances time)."""
        t = (self._n + np.arange(n, dtype=np.float64)) / self._sample_rate
        x = np.zeros(n, dtype=np.complex128)
        tuner_freq = self._center_freq + self.lo_offset_hz
        for em in self.emitters:
            x += em.render(t, tuner_freq, self._sample_rate)
        if self.noise_dbfs is not None:
            sigma = math.sqrt(10.0 ** (self.noise_dbfs / 10.0) / 2.0)
            # Draw interleaved (I, Q) pairs in one call so the random stream is consumed in
            # the same order however the output is chunked.
            x += sigma * self._rng.standard_normal(2 * n).view(np.complex128)
        if self.emulate_rtlsdr:
            x += self.dc_offset
            x = cu8_to_cf32(cf32_to_cu8(x.astype(np.complex64))).astype(np.complex128)
        if self.lo_offset_hz:
            # Shift the wanted frequency back to 0 Hz; closed-form phase => chunk-invariant.
            x *= np.exp(2j * math.pi * self.lo_offset_hz * t)
        out = x.astype(np.complex64)
        self._n += n
        return out

    def capture(self, num_samples: int) -> ComplexArray:
        """Capture ``num_samples`` at the current tuning (for the scanner)."""
        return self.generate(num_samples)

    def _stream(self, block_size: int) -> Iterator[ComplexArray]:
        self._reset_time()
        t0 = time.monotonic()
        produced = 0
        while self.num_samples is None or produced < self.num_samples:
            n = block_size
            if self.num_samples is not None:
                n = min(n, self.num_samples - produced)
            block = self.generate(n)
            produced += n
            if self.realtime:
                delay = t0 + produced / self._sample_rate - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
            yield block


def default_scene() -> list[Emitter]:
    """A small virtual RF environment used by ``--simulate`` in the CLI.

    * FM broadcast stations (88-108 MHz) carrying chords of audio tones, all but the one at 99.5 MHz
      with RDS,
    * an AM airband carrier at 121.5 MHz,
    * five invented airband stations that transmit now and then, two of them on neighboring
      8.33 kHz channels,
    * random data at 137.9 MHz that looks like a weather satellite,
    * an SSTV station at 145.8 MHz that repeats a test card in PD120,
    * packets from invented stations at 145.825 and 437.825 MHz, the second 6 kHz too high,
    * an NBFM carrier at 146.52 MHz,
    * four invented weather balloons near 403 MHz: one rises, one bursts after 50 seconds, one is
      encrypted, and one is far from the others at 405.5 MHz,
    * an OOK/PWM ISM sensor at 433.92 MHz,
    * two invented thermometers and two invented tyre sensors, also there,
    * six invented aircraft sending ADS-B at 1090 MHz, one of them without its position,
    * invented ships, buoys and a base station sending AIS at 161.975 and 162.025 MHz, one ship
      without its position,
    * echoes of meteors, an aircraft and a satellite at the frequencies of ``meteors.toml``,
      and echoes of a distant FM station at 76.5 MHz,
    * a CW carrier at 7.1 MHz (HF, for direct-sampling presets).
    """
    # Imported here because the simulated echoes are emitters themselves.
    from radiokit.meteors.simulation import echo_traffic
    from radiokit.meteors.transmitters import built_in_transmitters

    return [
        *fm_stations(),
        AmTone(121.5e6, audio_hz=800.0, mod_index=0.6, power_dbfs=-30),
        *airband_stations(),
        QpskNoise(137.9e6),
        SstvStation(145.8e6, power_dbfs=-30),
        PacketTraffic(145.825e6, packets()),
        PacketTraffic(437.825e6, packets(), offset_hz=6e3),
        FmTone(146.52e6, audio_hz=1000.0, deviation_hz=3e3, power_dbfs=-30),
        *(SondeTraffic(sonde) for sonde in sondes()),
        OokPwm(433.92e6, power_dbfs=-25, interval_s=0.25),
        SensorTraffic(433.92e6, sensors()),
        AdsbTraffic(aircraft()),
        *(AisTraffic(ais_stations(), channel) for channel in (0, 1)),
        *(echo_traffic(t.freq) for t in built_in_transmitters().values()),
        echo_traffic(76.5e6, "fm"),
        Tone(7.1e6, power_dbfs=-30),
    ]


def simulated_radio(settings: RadioSettings, realtime: bool = True) -> SyntheticSource:
    """A stand-in for a dongle with ``settings``, receiving :func:`default_scene`.

    Used by ``--simulate`` on the command line and by the browser interface.
    """
    return SyntheticSource(
        settings.sample_rate,
        settings.center_freq,
        default_scene(),
        # ~1 LSB of the 8-bit ADC, like a dongle at sensible gain (dithers quantization)
        noise_dbfs=-42,
        realtime=realtime,
        emulate_rtlsdr=True,
        lo_offset_hz=settings.lo_offset_hz,
        seed=time.time_ns() // 1_000_000_000,
    )
