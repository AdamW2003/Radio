"""The listening receiver: click-free changes and unbroken timing."""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np
import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")

from helpers import dominant_freq
from radiokit.dsp.types import ComplexArray
from radiokit.server.config import SAMPLE_RATES, block_size_for
from radiokit.server.receiver import (
    AUDIO_RATE,
    MODES,
    Receiver,
    ReceiverSettings,
    channel_fits,
    mode_options,
    place_center,
)
from radiokit.server.workers import IqBlock
from radiokit.sources import AmTone, Emitter, FmTone, SyntheticSource, Tone

FS = 1.024e6
CENTER = 100e6
BLOCK = 16_384


def signal(seconds: float, *emitters: Emitter, noise: float | None = -70) -> ComplexArray:
    src = SyntheticSource(FS, CENTER, emitters, noise_dbfs=noise)
    return src.generate(int(seconds * FS))


def blocks(x: ComplexArray, start: int = 0, center: float = CENTER) -> Iterator[IqBlock]:
    for i in range(0, x.size, BLOCK):
        yield IqBlock(x[i : i + BLOCK], start + i, center, FS, 1)


def listen(rx: Receiver, x: ComplexArray, **kw: float) -> np.ndarray:
    return np.concatenate([rx.process(b).samples for b in blocks(x, **kw)])  # type: ignore[arg-type]


STATION = FmTone(100.2e6, audio_hz=1000, deviation_hz=3e3, power_dbfs=-20)
NBFM = ReceiverSettings(freq=100.2e6, mode="nbfm")


def largest_step(audio: np.ndarray) -> float:
    return float(np.max(np.abs(np.diff(audio))))


def test_every_mode_works_at_every_rate_and_bandwidth() -> None:
    for rate in SAMPLE_RATES:
        x = np.zeros(block_size_for(rate), dtype=np.complex64)
        for mode, limits in MODES.items():
            for bandwidth in (limits.min_bandwidth, None, limits.max_bandwidth):
                s = ReceiverSettings(freq=1e8, mode=mode, bandwidth_hz=bandwidth)  # type: ignore[arg-type]
                center = place_center(s.freq, s.bandwidth, rate)
                assert channel_fits(s.freq, s.bandwidth, center, rate)
                rx = Receiver(s)
                n = sum(rx.process(IqBlock(x, i * x.size, center, rate, 1)).samples.size
                        for i in range(8))  # fmt: skip
                assert n == pytest.approx(8 * x.size / rate * AUDIO_RATE, abs=4), (rate, mode)


def test_tuning_between_two_stations_does_not_click() -> None:
    other = FmTone(99.8e6, audio_hz=600, deviation_hz=3e3, power_dbfs=-20)
    rx = Receiver(NBFM)
    x = signal(0.6, STATION, other)
    half = x.size // 2 // BLOCK * BLOCK
    first = listen(rx, x[:half])
    rx.settings = NBFM.model_copy(update={"freq": 99.8e6})
    second = listen(rx, x[half:], start=half)
    assert dominant_freq(first[5000:], AUDIO_RATE) == pytest.approx(1000, abs=10)
    assert dominant_freq(second[2000:], AUDIO_RATE) == pytest.approx(600, abs=10)
    settled = int(0.03 * AUDIO_RATE)
    assert dominant_freq(second[settled : settled + 2400], AUDIO_RATE) == pytest.approx(600, abs=30)


def test_dragging_the_marker_is_smooth() -> None:
    """A little detuning at a time must not add anything to the audio but a slow drift."""
    rx = Receiver(NBFM)
    x = signal(0.8, STATION)
    out = []
    for i, b in enumerate(blocks(x)):
        rx.settings = NBFM.model_copy(update={"freq": 100.2e6 + 40.0 * (i % 30)})
        out.append(rx.process(b).samples)
    audio = np.concatenate(out)[5000:]
    clean = 0.6 * 2 * np.pi * 1000 / AUDIO_RATE  # steepest slope of the 1 kHz tone
    assert largest_step(audio) < clean * 1.4


@pytest.mark.parametrize(
    "change",
    [{"bandwidth_hz": 20e3}, {"bandwidth_hz": 9e3}, {"squelch_db": -50.0}, {"mode": "am"}],
)
def test_other_changes_do_not_click(change: dict[str, float]) -> None:
    rx = Receiver(NBFM)
    x = signal(0.6, STATION)
    half = x.size // 2 // BLOCK * BLOCK
    first = listen(rx, x[:half])
    rx.settings = ReceiverSettings(**{**NBFM.model_dump(), **change})  # type: ignore[arg-type]
    second = listen(rx, x[half:], start=half)
    joined = np.concatenate([first, second])[5000:]
    assert largest_step(joined) < 0.6 * 2 * np.pi * 1000 / AUDIO_RATE * 1.4
    assert joined.size + 5000 == pytest.approx(x.size / FS * AUDIO_RATE, abs=4)


def test_am_level_settles_quickly_after_a_strong_station() -> None:
    """The AGC must not stay turned down for a second after leaving a strong signal."""
    strong = AmTone(100.2e6, audio_hz=1000, mod_index=0.5, power_dbfs=-10)
    weak = AmTone(99.8e6, audio_hz=1000, mod_index=0.5, power_dbfs=-50)
    rx = Receiver(ReceiverSettings(freq=100.2e6, mode="am"))
    x = signal(1.2, strong, weak, noise=-80)
    half = x.size // 2 // BLOCK * BLOCK
    listen(rx, x[:half])
    rx.settings = ReceiverSettings(freq=99.8e6, mode="am")
    after = listen(rx, x[half:], start=half)
    window = after[int(0.15 * AUDIO_RATE) : int(0.25 * AUDIO_RATE)]
    assert np.std(window) > 0.5 * np.std(after[-4800:])


def test_lost_samples_become_silence_of_the_same_length() -> None:
    rx = Receiver(NBFM)
    x = signal(0.5, STATION)
    lost = int(0.1 * FS)
    a = listen(rx, x[: 10 * BLOCK])
    b = listen(rx, x[10 * BLOCK + lost :], start=10 * BLOCK + lost)
    assert a.size + b.size == pytest.approx(x.size / FS * AUDIO_RATE, abs=4)
    assert np.all(b[:4700] == 0)
    assert np.std(b[6000:]) > 0.3


def test_blocks_from_before_a_hardware_move_are_silent() -> None:
    """After tuning far away, queued blocks still belong to the old band."""
    rx = Receiver(ReceiverSettings(freq=433e6, mode="nbfm"))
    chunk = rx.process(next(blocks(signal(0.02, STATION))))
    assert chunk.level_db is None
    assert np.all(chunk.samples == 0)
    assert chunk.samples.size == pytest.approx(BLOCK / FS * AUDIO_RATE, abs=1)


def test_meter_and_clipping() -> None:
    rx = Receiver(NBFM)
    for b in blocks(signal(0.1, Tone(100.2e6, power_dbfs=-30), noise=None)):
        chunk = rx.process(b)
    assert chunk.level_db == pytest.approx(-30, abs=0.3)
    assert chunk.clipped == 0
    loud = np.full(BLOCK, 1 + 0.2j, dtype=np.complex64)
    assert Receiver(NBFM).process(IqBlock(loud, 0, CENTER, FS, 1)).clipped == 1


def test_only_wbfm_uses_deemphasis() -> None:
    assert ReceiverSettings(freq=1e8, mode="nbfm").make_demodulator(FS, 0).deemphasis_us == 0  # type: ignore[attr-defined]
    wide = ReceiverSettings(freq=1e8, mode="wbfm", deemphasis_us=75)
    assert wide.make_demodulator(FS, 0).deemphasis_us == 75  # type: ignore[attr-defined]


def test_drawn_passband_matches_the_filters() -> None:
    """The edges the browser draws are where the audio really stops."""
    for mode in mode_options():
        if not mode["side"]:
            assert (mode["near"], mode["far_ratio"]) == (0, 0.5)
            continue
        bandwidth = 6e3
        edge = mode["far_ratio"] * bandwidth
        level = {}
        for f in (edge - 300, edge + 300):
            side = mode["side"]
            tones = [Tone(100.2e6 + side * hz, power_dbfs=-30) for hz in (1000, f)]
            rx = Receiver(ReceiverSettings(freq=100.2e6, mode=mode["name"], bandwidth_hz=bandwidth))
            chunks = [rx.process(b) for b in blocks(signal(0.3, *tones, noise=None))]
            audio = np.concatenate([c.samples for c in chunks])[-9600:]  # 5 Hz per bin
            spectrum = np.abs(np.fft.rfft(audio * np.hanning(audio.size)))
            level[f] = spectrum[round(f / 5)] / spectrum[200]
        assert level[edge - 300] > 0.7
        assert level[edge + 300] < 0.01
