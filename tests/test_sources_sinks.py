"""Sources, sinks, the SigMF round trip and the pipeline runner."""

from __future__ import annotations

import asyncio
import json
import wave
from pathlib import Path

import numpy as np
import pytest
import sigmf

from helpers import dominant_freq
from radiokit.dsp import psd
from radiokit.dsp.power import band_power_db, power_dbfs
from radiokit.pipeline import run_pipeline
from radiokit.sinks import NullSink, RawRecorder, SigMFRecorder, WavSink
from radiokit.sources import (
    AmTone,
    FileSource,
    FmTone,
    OokPwm,
    SyntheticSource,
    Tone,
    read_recording_info,
)
from radiokit.sources.synthetic import QpskNoise


def _collect(src, block_size: int = 4096) -> np.ndarray:
    with src:
        return np.concatenate(list(src.stream(block_size)))


class TestSyntheticSource:
    def test_tone_appears_at_offset(self) -> None:
        src = SyntheticSource(1.024e6, 100e6, [Tone(100.2e6, power_dbfs=-10)], num_samples=65536)
        x = _collect(src)
        assert x.size == 65536
        assert dominant_freq(x, 1.024e6) == pytest.approx(200e3, abs=20)

    def test_retune_moves_signal(self) -> None:
        src = SyntheticSource(1.024e6, 100e6, [Tone(100.2e6)], noise_dbfs=None)
        src.tune(100.3e6)
        assert dominant_freq(src.capture(8192), 1.024e6) == pytest.approx(-100e3, abs=200)

    def test_out_of_band_emitter_absent(self) -> None:
        src = SyntheticSource(1.024e6, 100e6, [Tone(200e6)], noise_dbfs=None)
        assert np.all(src.capture(1000) == 0)

    def test_chunk_invariance(self) -> None:
        emitters = [FmTone(100.1e6), AmTone(99.9e6), OokPwm(100.05e6)]
        a = _collect(SyntheticSource(1e6, 100e6, emitters, num_samples=50_000), 50_000)
        b = _collect(SyntheticSource(1e6, 100e6, emitters, num_samples=50_000), 777)
        assert np.array_equal(a, b)

    def test_noise_power(self) -> None:
        x = _collect(SyntheticSource(1e6, 1e8, noise_dbfs=-30, num_samples=200_000))
        assert 10 * np.log10(np.mean(np.abs(x) ** 2)) == pytest.approx(-30, abs=0.1)

    def test_emulate_rtlsdr_is_cu8_exact_with_dc(self) -> None:
        src = SyntheticSource(1e6, 1e8, noise_dbfs=-30, num_samples=10_000, emulate_rtlsdr=True)
        x = _collect(src)
        grid = x.view(np.float32) * 127.5 + 127.5
        assert np.allclose(grid, np.rint(grid), atol=1e-4)
        assert abs(np.mean(x) - (0.01 + 0.006j)) < 0.005
        assert src.info().native_datatype == "cu8"

    def test_lo_offset_moves_dc_spike_not_signal(self) -> None:
        src = SyntheticSource(1.024e6, 100e6, [Tone(100e6, -20)], noise_dbfs=-60,
                              emulate_rtlsdr=True, lo_offset_hz=200e3)  # fmt: skip
        spec = psd(src.capture(65536), 1.024e6, nfft=1024)
        assert spec.peak()[0] == pytest.approx(0, abs=spec.bin_hz)  # wanted signal centered
        spike = spec.power_db[np.argmin(np.abs(spec.freqs - 200e3))]
        assert spike > np.median(spec.power_db) + 20  # DC spike moved to +200 kHz
        assert src.info().extra["lo_offset_hz"] == 200e3


class TestSigMFRoundTrip:
    @pytest.mark.parametrize("datatype", ["cu8", "cf32_le"])
    def test_synthetic_to_sigmf_to_file(self, tmp_path: Path, datatype: str) -> None:
        src = SyntheticSource(
            2.4e6,
            433.92e6,
            [Tone(434.0e6, -6)],
            noise_dbfs=-40,
            num_samples=100_000,
            emulate_rtlsdr=True,
        )
        original = _collect(src, 100_000)
        src2 = SyntheticSource(
            2.4e6, 433.92e6, [Tone(434.0e6, -6)], noise_dbfs=-40, emulate_rtlsdr=True
        )
        rec = SigMFRecorder.from_source_info(
            tmp_path / "rec", src2.info(), datatype=datatype, description="unit test"
        )
        rec.annotate(
            1000, 500, label="burst", comment="test", freq_lower=433.9e6, freq_upper=434.1e6
        )
        res = run_pipeline(src2, [rec], num_samples=100_000, block_size=8192)
        assert res.samples == 100_000

        # Metadata
        info = read_recording_info(tmp_path / "rec.sigmf-meta")
        assert info.datatype == datatype
        assert info.sample_rate == 2.4e6
        assert info.center_freq == 433.92e6
        assert info.num_samples == 100_000
        assert info.datetime and info.datetime.endswith("Z")
        assert info.annotations[0]["core:label"] == "burst"
        assert "SyntheticSource" in info.hardware

        # Valid per the official library, including checksum
        meta = sigmf.fromfile(str(tmp_path / "rec.sigmf-meta"))
        assert meta.get_global_field("core:datatype") == datatype

        # Samples identical (cu8 lossless for dongle-like data)
        back = _collect(FileSource(tmp_path / "rec"), 3000)
        assert back.size == original.size
        assert np.max(np.abs(back - original)) < 1e-6

    def test_refuses_overwrite(self, tmp_path: Path) -> None:
        for _ in range(2):
            rec = SigMFRecorder(tmp_path / "x", 1e6, 1e8)
            if (tmp_path / "x.sigmf-meta").exists():
                with pytest.raises(FileExistsError):
                    rec.open()
            else:
                with rec:
                    rec.write(np.zeros(10, np.complex64))

    def test_metadata_written_on_interrupt(self, tmp_path: Path) -> None:
        class Boom(SyntheticSource):
            def _stream(self, block_size):  # type: ignore[no-untyped-def]
                yield self.generate(block_size)
                raise KeyboardInterrupt

        rec = SigMFRecorder(tmp_path / "int", 1e6, 1e8)
        res = run_pipeline(Boom(1e6, 1e8), [rec], block_size=1000)
        assert res.interrupted
        assert read_recording_info(tmp_path / "int").num_samples == 1000

    def test_drop_events_become_annotations(self, tmp_path: Path) -> None:
        class Lossy(SyntheticSource):
            def _stream(self, block_size):  # type: ignore[no-untyped-def]
                for i in range(3):
                    if i == 2:
                        self.stats.record_drop(self.stats.samples_delivered, 5000)
                    yield self.generate(block_size)

        rec = SigMFRecorder(tmp_path / "lossy", 1e6, 1e8)
        null = NullSink()
        res = run_pipeline(Lossy(1e6, 1e8), [rec, null], block_size=1000)
        assert res.dropped_samples == 5000
        assert null.dropped == [(2000, 5000)]
        ann = read_recording_info(tmp_path / "lossy").annotations
        assert ann[0]["core:sample_start"] == 2000
        assert ann[0]["radiokit:dropped_samples"] == 5000


class TestFileSource:
    def test_raw_cu8(self, tmp_path: Path) -> None:
        x = SyntheticSource(1e6, 1e8, [Tone(1.001e8)], emulate_rtlsdr=True).capture(5000)
        with RawRecorder(tmp_path / "cap", "cu8") as r:
            r.write(x)
        assert (tmp_path / "cap.cu8").stat().st_size == 10_000
        with pytest.raises(ValueError, match="sample rate"):
            FileSource(tmp_path / "cap.cu8")
        back = _collect(FileSource(tmp_path / "cap.cu8", sample_rate=1e6, center_freq=1e8))
        assert np.allclose(back, x, atol=1e-6)

    def test_raw_cf32(self, tmp_path: Path) -> None:
        x = (np.arange(10) * (1 + 1j)).astype(np.complex64)
        x.tofile(tmp_path / "a.cf32")
        back = _collect(FileSource(tmp_path / "a.cf32", sample_rate=1e6))
        assert np.array_equal(back, x)

    def test_start_duration_loop(self, tmp_path: Path) -> None:
        x = (np.arange(1000) * (1 + 0j)).astype(np.complex64)
        x.tofile(tmp_path / "a.cf32")
        src = FileSource(tmp_path / "a.cf32", sample_rate=1000, start_s=0.1, duration_s=0.2)
        assert np.array_equal(_collect(src, 64), x[100:300])
        looped = FileSource(tmp_path / "a.cf32", sample_rate=1000, loop=True)
        with looped:
            gen = looped.stream(600)
            got = np.concatenate([next(gen) for _ in range(4)])
            gen.close()
        assert np.array_equal(got[:1000], x) and np.array_equal(got[1000:1200], x[:200])

    def test_realtime_throttles(self, tmp_path: Path) -> None:
        import time

        np.zeros(2000, np.complex64).tofile(tmp_path / "z.cf32")
        src = FileSource(tmp_path / "z.cf32", sample_rate=10_000, realtime=True)
        t0 = time.monotonic()
        _collect(src, 500)
        assert time.monotonic() - t0 >= 0.18

    def test_missing(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            FileSource(tmp_path / "nope.sigmf-meta")


def test_wav_sink(tmp_path: Path) -> None:
    sig = np.sin(2 * np.pi * 440 * np.arange(4800) / 48_000).astype(np.float32) * 1.2
    with WavSink(tmp_path / "a.wav", 48_000) as w:
        w.write(sig[:2000])
        w.write(sig[2000:])
    assert w.clipped > 0
    with wave.open(str(tmp_path / "a.wav")) as r:
        assert r.getframerate() == 48_000 and r.getnframes() == 4800 and r.getsampwidth() == 2


def test_pipeline_duration_exact() -> None:
    null = NullSink()
    res = run_pipeline(SyntheticSource(1e6, 1e8), [null], duration_s=0.0123, block_size=1000)
    assert res.samples == null.samples == 12_300


def test_astream() -> None:
    async def main() -> list[np.ndarray]:
        src = SyntheticSource(1e6, 1e8, num_samples=10_000)
        return [b async for b in src.astream(block_size=3000)]

    blocks = asyncio.run(main())
    assert [b.size for b in blocks] == [3000, 3000, 3000, 1000]


def test_astream_early_exit_stops_worker() -> None:
    async def main() -> int:
        src = SyntheticSource(1e6, 1e8)  # endless
        n = 0
        async for _ in src.astream(block_size=1000):
            n += 1
            if n == 5:
                break
        return n

    assert asyncio.run(main()) == 5


def test_committed_samples_are_valid() -> None:
    from conftest import SAMPLES_DIR

    metas = sorted(SAMPLES_DIR.glob("*.sigmf-meta"))
    assert metas, "committed sample recordings missing; run `make fixtures`"
    total = 0
    for m in metas:
        meta = json.loads(m.read_text())
        assert meta["global"]["core:datatype"] == "cu8"
        sigmf.fromfile(str(m))  # validates schema and checksum
        total += m.with_suffix(".sigmf-data").stat().st_size
        spec = psd(_collect(FileSource(m), 65536), 250e3, nfft=1024)
        assert spec.num_averages > 10
    assert total < 512 * 1024, "keep committed fixtures small"


def test_random_data_fills_the_channel_of_a_weather_satellite() -> None:
    """The simulated signal has the width and power it says, and no jumps between blocks."""
    station = QpskNoise(137.9e6, power_dbfs=-20)
    t = np.arange(200_000) / 1.024e6
    whole = station.render(t, 138.15e6, 1.024e6)
    parts = [station.render(p, 138.15e6, 1.024e6) for p in np.split(t, [1, 777, 50_001])]
    np.testing.assert_allclose(np.concatenate(parts), whole, atol=1e-9)
    assert power_dbfs(whole) == pytest.approx(-20, abs=1)
    spec = psd(whole.astype(np.complex64), 1.024e6, nfft=1024)
    inside = band_power_db(spec, -250e3 - 60e3, -250e3 + 60e3)
    assert inside == pytest.approx(power_dbfs(whole), abs=0.1)
