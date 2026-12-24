"""Known-answer tests for the DSP building blocks."""

from __future__ import annotations

import numpy as np
import pytest
from scipy import signal

from helpers import dominant_freq, process_in_chunks, tone
from radiokit.demod import Channelizer
from radiokit.dsp import (
    Agc,
    DcBlocker,
    Decimator,
    FirFilter,
    IirFilter,
    Nco,
    Resampler,
    Squelch,
    WaterfallBuilder,
    WelchAccumulator,
    band_power_db,
    cf32_to_cu8,
    choose_decimation,
    clip_fraction,
    cu8_to_cf32,
    design_bandpass_complex,
    design_lowpass,
    freq_shift,
    from_datatype,
    noise_floor_db,
    power_dbfs,
    psd,
    rational_ratio,
    remove_dc,
    snr_db,
    spectrogram,
    to_datatype,
)
from radiokit.dsp.resample import design_resampler_taps
from radiokit.dsp.window import enbw_bins, get_window

FS = 2.4e6


# --- conversion -----------------------------------------------------------------------------
class TestConvert:
    def test_cu8_mapping(self) -> None:
        raw = np.array([0, 255, 127, 128], dtype=np.uint8)
        x = cu8_to_cf32(raw)
        assert x.dtype == np.complex64
        assert x[0] == pytest.approx(complex(-1, 1))
        assert x[1].real == pytest.approx(-0.5 / 127.5)
        assert x[1].imag == pytest.approx(0.5 / 127.5)

    def test_cu8_roundtrip_is_lossless(self) -> None:
        raw = np.arange(256, dtype=np.uint8).repeat(2)
        assert np.array_equal(cf32_to_cu8(cu8_to_cf32(raw)), raw)

    def test_cu8_odd_length_rejected(self) -> None:
        with pytest.raises(ValueError):
            cu8_to_cf32(b"\x00\x01\x02")

    def test_cu8_clips(self) -> None:
        q = cf32_to_cu8(np.array([2 + 2j, -2 - 2j], dtype=np.complex64))
        assert q.tolist() == [255, 255, 0, 0]

    @pytest.mark.parametrize("dt", ["cu8", "ci8", "ci16_le", "cf32_le"])
    def test_datatype_roundtrip(self, dt: str, rng: np.random.Generator) -> None:
        x = (0.5 * (rng.uniform(-1, 1, 1000) + 1j * rng.uniform(-1, 1, 1000))).astype(np.complex64)
        y = from_datatype(to_datatype(x, dt), dt)
        tol = {"cu8": 1 / 127.5, "ci8": 1 / 128, "ci16_le": 1 / 32768, "cf32_le": 0}[dt]
        assert np.max(np.abs(y - x)) <= tol * 0.75 + 1e-7


# --- mixer ----------------------------------------------------------------------------------
class TestMixer:
    def test_shift_moves_tone(self) -> None:
        x = tone(100e3, FS, 65536)
        y, _ = freq_shift(x, -150e3, FS)
        assert dominant_freq(y, FS) == pytest.approx(-50e3, abs=FS / 65536)

    def test_nco_is_seamless_across_blocks(self) -> None:
        x = tone(10e3, FS, 50_000)
        whole, _ = freq_shift(x, 123_456.7, FS)
        nco = Nco(123_456.7, FS)
        chunked = process_in_chunks(nco.process, x)
        assert np.max(np.abs(chunked - whole)) < 1e-4

    def test_zero_shift_is_identity(self) -> None:
        x = tone(1e3, FS, 100)
        assert Nco(0.0, FS).process(x) is x


# --- filters --------------------------------------------------------------------------------
class TestFilters:
    def test_lowpass_response(self) -> None:
        taps = design_lowpass(100e3, FS, transition_hz=40e3, atten_db=60)
        assert taps.size % 2 == 1
        w, h = signal.freqz(taps, worN=8192, fs=FS)
        db = 20 * np.log10(np.abs(h) + 1e-12)
        assert np.all(np.abs(db[w < 75e3]) < 0.1)  # flat pass band
        assert np.all(db[w > 125e3] < -55)  # stop band

    def test_complex_bandpass_rejects_mirror(self) -> None:
        h = design_bandpass_complex(300, 3000, 48_000, transition_hz=300)
        f = FirFilter(h)
        pos = f.process(tone(1500, 48_000, 20_000))[2000:]
        f.reset()
        neg = f.process(tone(-1500, 48_000, 20_000))[2000:]
        assert power_dbfs(pos) > -0.5
        assert power_dbfs(neg) < -55

    def test_fir_chunk_invariance(self, rng: np.random.Generator) -> None:
        taps = design_lowpass(50e3, FS)
        x = (rng.standard_normal(30_000) + 1j * rng.standard_normal(30_000)).astype(np.complex64)
        whole = FirFilter(taps).process(x)
        f = FirFilter(taps)
        chunked = process_in_chunks(f.process, x)
        ref = signal.lfilter(taps, 1, x)
        assert np.allclose(whole, ref, atol=1e-5)
        assert np.allclose(chunked, whole, atol=1e-5)

    def test_iir_chunk_invariance(self, rng: np.random.Generator) -> None:
        b, a = signal.butter(4, 0.1)
        x = rng.standard_normal(20_000).astype(np.float32)
        whole = IirFilter(b, a).process(x)
        f = IirFilter(b, a)
        assert np.allclose(process_in_chunks(f.process, x), whole, atol=1e-5)


# --- resampling -----------------------------------------------------------------------------
class TestResample:
    def test_rational_ratio(self) -> None:
        assert rational_ratio(2.4e6, 48e3) == pytest.approx(1 / 50)
        r = rational_ratio(256e3, 48e3)
        assert (r.numerator, r.denominator) == (3, 16)

    def test_choose_decimation(self) -> None:
        assert choose_decimation(2.4e6, 240e3) == 10
        assert choose_decimation(250e3, 240e3) == 1
        assert choose_decimation(100e3, 240e3) == 1

    @pytest.mark.parametrize(("up", "down"), [(1, 10), (3, 16), (6, 25), (2, 1), (63, 64)])
    def test_streaming_matches_upfirdn(self, up: int, down: int, rng: np.random.Generator) -> None:
        h = design_resampler_taps(up, down)
        x = (rng.standard_normal(12_345) + 1j * rng.standard_normal(12_345)).astype(np.complex64)
        ref = signal.upfirdn(h, x, up, down)
        r = Resampler(up, down, h)
        y = process_in_chunks(r.process, x)
        assert y.size == (x.size * up - 1) // down + 1
        assert np.max(np.abs(y - ref[: y.size])) < 1e-5

    def test_decimation_keeps_inband_rejects_outofband(self) -> None:
        fs_out = FS / 10
        d = Decimator(10)
        inband = d.process(tone(50e3, FS, 240_000))
        assert dominant_freq(inband[200:], fs_out) == pytest.approx(50e3, abs=fs_out / 23_800)
        assert power_dbfs(inband[200:]) == pytest.approx(0.0, abs=0.2)
        d.reset()
        # 330 kHz would alias to 330 - 240 = 90 kHz without the anti-alias filter.
        outband = d.process(tone(330e3, FS, 240_000))
        assert power_dbfs(outband[200:]) < -55

    def test_resampler_for_rates_with_cutoff(self) -> None:
        r = Resampler.for_rates(240e3, 48e3, cutoff_hz=5e3)
        assert r.ratio == pytest.approx(48e3 / 240e3)
        x = tone(3e3, 240e3, 48_000) + tone(15e3, 240e3, 48_000)
        y = r.process(x)[500:]
        spec = psd(y, 48e3, nfft=4096)
        p3 = spec.power_db[np.argmin(np.abs(spec.freqs - 3e3))]
        p15 = spec.power_db[np.argmin(np.abs(spec.freqs - 15e3))]
        assert p3 == pytest.approx(0.0, abs=0.5)
        assert p15 < -50


# --- DC removal / AGC -----------------------------------------------------------------------
class TestDcAgc:
    def test_dc_blocker_removes_offset(self) -> None:
        x = (tone(5e3, 48e3, 48_000, amp=0.5) + (0.3 + 0.2j)).astype(np.complex64)
        y = DcBlocker(48e3, cutoff_hz=10).process(x)
        assert abs(np.mean(y[24_000:])) < 1e-3
        assert power_dbfs(y[24_000:]) == pytest.approx(
            power_dbfs(x[24_000:] - (0.3 + 0.2j)), abs=0.1
        )

    def test_dc_blocker_chunk_invariance(self, rng: np.random.Generator) -> None:
        x = (rng.standard_normal(10_000) + 0.5).astype(np.complex64)
        whole = DcBlocker(FS, 100).process(x)
        b = DcBlocker(FS, 100)
        assert np.allclose(process_in_chunks(b.process, x), whole, atol=1e-5)

    def test_remove_dc(self) -> None:
        x = np.ones(100, dtype=np.complex64) * (2 + 1j)
        assert np.allclose(remove_dc(x), 0)

    def test_agc_levels_weak_and_strong(self) -> None:
        for amp in (0.001, 0.8):
            agc = Agc(48e3, target=0.3, time_constant_s=0.01)
            y = agc.process(tone(1e3, 48e3, 48_000, amp=amp))
            assert np.mean(np.abs(y[10_000:])) == pytest.approx(0.3, rel=0.02)

    def test_agc_chunk_invariance(self) -> None:
        x = tone(1e3, 48e3, 20_000, amp=0.1) * np.linspace(0.2, 2, 20_000).astype(np.float32)
        whole = Agc(48e3).process(x)
        a = Agc(48e3)
        assert np.allclose(process_in_chunks(a.process, x), whole, atol=1e-5)


# --- spectrum / power -----------------------------------------------------------------------
class TestSpectrum:
    def test_psd_peak_at_tone(self) -> None:
        x = tone(100e3, FS, 2**16, amp=0.5)
        spec = psd(x, FS, nfft=4096, center_freq=433.92e6)
        f, p = spec.peak()
        assert f - 433.92e6 == pytest.approx(100e3, abs=spec.bin_hz)
        assert p == pytest.approx(20 * np.log10(0.5), abs=1.5)  # scalloping < 1.5 dB (Hann)

    def test_psd_negative_frequency(self) -> None:
        spec = psd(tone(-300e3, FS, 2**15), FS, nfft=2048)
        assert spec.peak()[0] == pytest.approx(-300e3, abs=spec.bin_hz)

    def test_psd_short_input_zero_padded(self) -> None:
        spec = psd(tone(1e3, FS, 100), FS, nfft=1024)
        assert spec.power_db.size == 1024

    def test_noise_floor_and_parseval(self, rng: np.random.Generator) -> None:
        n = 2**18
        sigma2 = 1e-4  # -40 dBFS total noise power
        x = (np.sqrt(sigma2 / 2) * (rng.standard_normal(n) + 1j * rng.standard_normal(n))).astype(
            np.complex64
        )
        spec = psd(x, FS, nfft=1024)
        # Per-bin floor = total power × ENBW / nfft
        expected = 10 * np.log10(sigma2 * spec.enbw_bins / 1024)
        assert noise_floor_db(spec.power_db) == pytest.approx(expected, abs=0.3)
        assert band_power_db(spec, -FS / 2, FS / 2) == pytest.approx(-40, abs=0.2)
        dens = psd(x, FS, nfft=1024, scaling="density")
        assert band_power_db(dens, -FS / 2, FS / 2) == pytest.approx(-40, abs=0.2)

    def test_snr_estimate(self, rng: np.random.Generator) -> None:
        n = 2**18
        noise = 0.01 * (rng.standard_normal(n) + 1j * rng.standard_normal(n)) / np.sqrt(2)
        x = (tone(200e3, FS, n, amp=0.1) + noise).astype(np.complex64)  # 20 dB in total power
        spec = psd(x, FS, nfft=1024)
        # in a 10 kHz band the noise is (10k / 2.4M) of the total -> SNR ≈ 20 + 23.8 dB
        expected = 20 + 10 * np.log10(FS / (spec.bin_hz * 5))
        assert snr_db(spec, 200e3, 5 * spec.bin_hz - 1) == pytest.approx(expected, abs=1.5)

    def test_power_dbfs(self) -> None:
        assert power_dbfs(tone(1e3, FS, 1000, amp=1.0)) == pytest.approx(0.0, abs=1e-5)
        assert power_dbfs(tone(1e3, FS, 1000, amp=0.1)) == pytest.approx(-20.0, abs=1e-4)

    def test_welch_accumulator_chunk_invariance(self, rng: np.random.Generator) -> None:
        x = (rng.standard_normal(50_000) + 1j * rng.standard_normal(50_000)).astype(np.complex64)
        ref = psd(x, FS, nfft=512, overlap=0.5)
        acc = WelchAccumulator(FS, nfft=512, overlap=0.5)
        process_in_chunks(lambda b: (acc.add(b), np.zeros(0))[1], x)
        got = acc.result()
        assert got.num_averages == ref.num_averages
        assert np.allclose(got.power_db, ref.power_db, atol=1e-6)

    def test_waterfall_streaming(self, rng: np.random.Generator) -> None:
        x = (rng.standard_normal(40_000) + 1j * rng.standard_normal(40_000)).astype(np.complex64)
        ref = spectrogram(x, FS, nfft=256, frames_per_row=4)
        wb = WaterfallBuilder(FS, nfft=256, frames_per_row=4)
        rows: list[np.ndarray] = []
        process_in_chunks(lambda b: (rows.extend(wb.add(b)), np.zeros(0))[1], x)
        assert len(rows) == ref.power_db.shape[0] == 40_000 // (256 * 4)
        assert np.allclose(np.vstack(rows), ref.power_db, atol=1e-6)
        assert ref.times[1] == pytest.approx(1024 / FS)

    def test_window_enbw(self) -> None:
        assert enbw_bins(get_window("hann", 4096)) == pytest.approx(1.5, abs=1e-3)
        assert enbw_bins(get_window("boxcar", 64)) == pytest.approx(1.0)


def test_clip_fraction() -> None:
    x = cu8_to_cf32(np.array([0, 128, 128, 128, 200, 255, 128, 128], dtype=np.uint8))
    assert clip_fraction(x) == pytest.approx(0.5)  # samples 0 and 2 of 4 are clipped
    assert clip_fraction(np.zeros(0, np.complex64)) == 0.0


def test_agc_fast_attack_slow_decay() -> None:
    fs = 48e3
    x = np.concatenate([np.full(24_000, 0.01), np.full(24_000, 1.0), np.full(24_000, 0.01)])
    y = Agc(fs, target=0.3, time_constant_s=0.5).process(x.astype(np.float32))
    assert y[2000] == pytest.approx(0.3, rel=0.05)  # bias correction: no start-up blast
    step = y[24_000:48_000]
    assert np.argmax(step < 0.35) < int(0.25 * fs)  # attack ~ τ/10 = 50 ms
    assert y[-1] < 0.3 * 0.5  # after the drop the gain recovers only slowly (τ = 0.5 s)


class TestSquelch:
    FS = 48e3

    @staticmethod
    def burst(levels_db: list[float], n: int = 4800) -> np.ndarray:
        return np.concatenate([np.full(n, 10 ** (db / 20), np.complex64) for db in levels_db])

    def run(self, x: np.ndarray, threshold: float | None, sizes: list[int] | None = None):  # type: ignore[no-untyped-def]
        gate = Squelch(self.FS, threshold)
        ones = np.ones(x.size, np.float32)
        i, out = 0, []
        for n in sizes or [x.size]:
            out.append(gate.process(x[i : i + n], ones[i : i + n]))
            i += n
        assert i == x.size
        return np.concatenate(out), gate

    def test_opens_and_closes(self) -> None:
        out, gate = self.run(self.burst([-80, -20, -80]), -50)
        assert np.all(out[:4800] == 0)
        assert out[9000] == pytest.approx(1)
        assert np.all(out[-1000:] == 0)
        assert not gate.is_open

    def test_hysteresis(self) -> None:
        out, _ = self.run(self.burst([-52, -49, -52, -54]), -50)
        assert out[4700] == 0  # below the threshold: stays closed
        assert out[14000] > 0.99  # same level, but it was open: stays open
        assert out[-1] == 0

    def test_fades_instead_of_switching(self) -> None:
        out, _ = self.run(self.burst([-80, -20, -80]), -50)
        assert np.max(np.abs(np.diff(out))) < 0.02

    def test_does_not_depend_on_block_size(self) -> None:
        x = self.burst([-80, -49, -52, -80])
        whole, _ = self.run(x, -50)
        parts, _ = self.run(x, -50, [1, 999, 4000, 7200, 7000])
        assert np.allclose(whole, parts, atol=1e-6)

    def test_open_without_a_threshold(self) -> None:
        out, gate = self.run(self.burst([-120]), None)
        assert gate.is_open
        assert out[-1] == pytest.approx(1)


def test_channelizer_retunes_without_a_phase_jump() -> None:
    fs = 1.024e6
    ch = Channelizer(fs, 100e3, 20e3, 48e3)
    x = tone(100e3, fs, 400_000)
    out = []
    for i, offset in enumerate([100e3, 101e3, 100e3, 99e3] * 5):
        ch.retune(offset)
        out.append(ch.process(x[i * 20_000 : (i + 1) * 20_000]))
    y = np.concatenate(out)[200:]
    turn = np.angle(y[1:] * np.conj(y[:-1])) * ch.output_rate / (2 * np.pi)
    assert np.max(np.abs(turn)) < 1100  # never more than the 1 kHz detuning
    with pytest.raises(ValueError, match="does not fit"):
        ch.retune(510e3)


def test_nco_keeps_its_phase_when_returned_to_zero() -> None:
    nco = Nco(1000.0, FS)
    ones = np.ones(777, np.complex64)
    last = nco.process(ones)[-1]
    nco.shift_hz = 0.0
    assert nco.process(ones)[0] == pytest.approx(last, abs=0.05)
