"""Demodulators with synthetic signals of known content."""

from __future__ import annotations

import math

import numpy as np
import pytest

from conftest import SAMPLES_DIR
from helpers import dominant_freq, process_in_chunks, tone
from radiokit.config import DemodSettings
from radiokit.demod import (
    DEMODULATORS,
    DeEmphasis,
    from_settings,
    make_demodulator,
    quadrature_demod,
)
from radiokit.sources import AmTone, FileSource, FmTone, SyntheticSource


def synth(emitters, rate: float = 2.4e6, center: float = 100e6, seconds: float = 0.3,
          noise: float | None = -60.0) -> np.ndarray:  # fmt: skip
    src = SyntheticSource(rate, center, emitters, noise_dbfs=noise, num_samples=int(rate * seconds))
    with src:
        return np.concatenate(list(src.stream(65536)))


def tone_level_db(audio: np.ndarray, fs: float, f: float) -> float:
    """Amplitude (dB) of a tone at f in real audio (Hann-windowed FFT, peak around f)."""
    w = np.hanning(audio.size)
    spec = np.abs(np.fft.rfft(audio * w)) / (w.sum() / 2)
    freqs = np.fft.rfftfreq(audio.size, 1 / fs)
    band = (freqs > f - 20) & (freqs < f + 20)
    return float(20 * np.log10(spec[band].max() + 1e-12))


def test_registry() -> None:
    assert {"wbfm", "nbfm", "am", "usb", "lsb"} <= set(DEMODULATORS)
    with pytest.raises(ValueError, match="available"):
        make_demodulator("qam", 1e6)


def test_quadrature_demod_frequency() -> None:
    fs = 1e6
    d, _ = quadrature_demod(tone(10e3, fs, 1000))
    assert np.allclose(d[1:], 2 * np.pi * 10e3 / fs, atol=1e-5)


@pytest.mark.parametrize("rate", [2.4e6, 2.048e6, 1.024e6, 250e3])
def test_wbfm_recovers_tone(rate: float) -> None:
    iq = synth([FmTone(100e6, audio_hz=1000, deviation_hz=75e3, power_dbfs=-10)], rate=rate)
    d = make_demodulator("wbfm", rate)
    audio = d.process(iq)
    assert d.output_rate == pytest.approx(48e3, rel=1e-3)
    assert audio.dtype == np.float32
    a = audio[audio.size // 3 :]
    assert dominant_freq(a, d.output_rate) == pytest.approx(1000, abs=5)
    # 75 kHz deviation → ±1 before de-emphasis; 1 kHz is ~0.4 dB down with 50 µs.
    assert np.max(np.abs(a)) == pytest.approx(10 ** (-0.41 / 20), abs=0.05)


def test_wbfm_with_offset_ignores_adjacent_station() -> None:
    iq = synth(
        [
            FmTone(100.3e6, audio_hz=1500, power_dbfs=-20),  # wanted: +300 kHz
            FmTone(100.0e6, audio_hz=700, power_dbfs=-6),  # strong station at center
        ]
    )
    audio = make_demodulator("wbfm", 2.4e6, offset_hz=300e3).process(iq)[5000:]
    assert dominant_freq(audio, 48e3) == pytest.approx(1500, abs=5)
    assert tone_level_db(audio, 48e3, 700) < tone_level_db(audio, 48e3, 1500) - 40


@pytest.mark.parametrize(("tau", "expected_db"), [(50.0, -10.4), (75.0, -13.7)])
def test_deemphasis_response(tau: float, expected_db: float) -> None:
    fs = 240e3
    de = DeEmphasis(fs, tau)
    t = np.arange(int(fs * 0.1)) / fs
    for f, want in ((500.0, -20 * math.log10(math.hypot(1, 2 * math.pi * 500 * tau * 1e-6))),
                    (10e3, expected_db)):  # fmt: skip
        de.reset()
        y = de.process(np.cos(2 * np.pi * f * t).astype(np.float32))[2000:]
        assert 20 * np.log10(np.max(np.abs(y))) == pytest.approx(want, abs=0.3)


def test_wbfm_deemphasis_shapes_treble() -> None:
    iq = synth([FmTone(100e6, audio_hz=[500.0, 10e3], deviation_hz=75e3, amplitudes=[0.4, 0.4])])
    for tau, expected in ((50, -10.4), (75, -13.7)):
        audio = make_demodulator("wbfm", 2.4e6, deemphasis_us=tau).process(iq)[4000:]
        diff = tone_level_db(audio, 48e3, 10e3) - tone_level_db(audio, 48e3, 500)
        assert diff == pytest.approx(expected, abs=1.0)
    flat = make_demodulator("wbfm", 2.4e6, deemphasis_us=0).process(iq)[4000:]
    assert tone_level_db(flat, 48e3, 10e3) - tone_level_db(flat, 48e3, 500) == pytest.approx(
        0, abs=0.7
    )


def test_nbfm_recovers_tone_and_scales_by_deviation() -> None:
    iq = synth([FmTone(146.52e6, audio_hz=1200, deviation_hz=2.5e3, power_dbfs=-20)],
               rate=1.024e6, center=146.52e6)  # fmt: skip
    d = make_demodulator("nbfm", 1.024e6, deviation_hz=2.5e3)
    audio = d.process(iq)[3000:]
    assert dominant_freq(audio, d.output_rate) == pytest.approx(1200, abs=5)
    assert np.max(np.abs(audio)) == pytest.approx(1.0, abs=0.08)


def test_am_recovers_tone_and_depth() -> None:
    for m in (0.3, 0.8):
        iq = synth([AmTone(121.5e6, audio_hz=800, mod_index=m, power_dbfs=-30)], rate=1.024e6,
                   center=121.5e6 - 200e3, seconds=0.6)  # fmt: skip
        d = make_demodulator("am", 1.024e6, offset_hz=200e3)
        audio = d.process(iq)[int(0.3 * d.output_rate) :]  # after AGC settles
        assert dominant_freq(audio, d.output_rate) == pytest.approx(800, abs=5)
        assert np.max(np.abs(audio)) == pytest.approx(m, rel=0.1)


@pytest.mark.parametrize(("mode", "wanted", "rejected"), [("usb", 1e3, -1e3), ("lsb", -1e3, 1e3)])
def test_ssb_sideband_selection(mode: str, wanted: float, rejected: float) -> None:
    fs = 1.024e6
    n = int(fs * 0.5)
    good = tone(wanted, fs, n, amp=0.05)
    bad = tone(rejected * 1.7, fs, n, amp=0.05)  # opposite sideband, different pitch
    d = make_demodulator(mode, fs)
    audio = d.process((good + bad).astype(np.complex64))[int(0.25 * d.output_rate) :]
    assert dominant_freq(audio, d.output_rate) == pytest.approx(1e3, abs=5)
    assert tone_level_db(audio, d.output_rate, 1700) < tone_level_db(audio, d.output_rate, 1e3) - 40


@pytest.mark.parametrize("mode", ["wbfm", "nbfm", "am", "usb", "lsb"])
def test_chunk_invariance(mode: str) -> None:
    rate = 1.024e6
    iq = synth([FmTone(100e6 + 2e3, audio_hz=900, deviation_hz=3e3), AmTone(100e6 + 1e3)],
               rate=rate, seconds=0.1)  # fmt: skip
    whole = make_demodulator(mode, rate).process(iq)
    d = make_demodulator(mode, rate)
    chunked = process_in_chunks(d.process, iq, sizes=[1000, 16384, 333, 70000])
    assert chunked.size == whole.size
    assert np.max(np.abs(chunked - whole)) < 1e-4


def test_squelch_silences_noise() -> None:
    noise = synth([], rate=1.024e6, noise=-30.0, seconds=0.1)
    d = make_demodulator("nbfm", 1.024e6, squelch_db=-20)
    assert np.all(d.process(noise) == 0) and d.squelched
    sig = synth([FmTone(100e6, audio_hz=1000, deviation_hz=3e3, power_dbfs=-10)], rate=1.024e6,
                seconds=0.1)  # fmt: skip
    assert np.any(d.process(sig) != 0) and not d.squelched


def test_offset_outside_band_rejected() -> None:
    with pytest.raises(ValueError, match="does not fit"):
        make_demodulator("wbfm", 250e3, offset_hz=100e3)


def test_from_settings() -> None:
    d = from_settings(DemodSettings(mode="wbfm", deemphasis_us=75), 2.4e6)
    assert d.deemphasis_us == 75  # type: ignore[attr-defined]


def test_committed_fm_sample_demodulates_to_1khz() -> None:
    src = FileSource(SAMPLES_DIR / "fm_broadcast_synthetic.sigmf-meta")
    d = make_demodulator("wbfm", src.sample_rate)
    with src:
        audio = np.concatenate([d.process(b) for b in src.stream(16384)])
    assert audio.size == pytest.approx(0.4 * 48e3, abs=10)
    assert dominant_freq(audio[2000:], d.output_rate) == pytest.approx(1000, abs=5)


@pytest.mark.parametrize("mode", ["usb", "lsb"])
def test_ssb_bandwidth_sets_the_audio_passband(mode: str) -> None:
    fs = 1.024e6
    f = 4000.0 if mode == "usb" else -4000.0
    x = (0.1 * np.exp(2j * np.pi * f * np.arange(300_000) / fs)).astype(np.complex64)
    narrow, wide = (
        make_demodulator(mode, fs, bandwidth_hz=bw, squelch_db=None).process(x)[7000:]
        for bw in (6e3, 10e3)
    )
    assert np.std(wide) > 0.1
    assert np.std(narrow) < 0.02 * np.std(wide)
