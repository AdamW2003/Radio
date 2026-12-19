"""RtlSdrSource behaviour against a fake device, plus opt-in real-hardware tests."""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest

from fake_rtlsdr import FakeRtlSdr
from radiokit.config import RadioSettings
from radiokit.device import LibrtlsdrUnavailableError, hardware_available, load_rtlsdr
from radiokit.dsp import cf32_to_cu8, psd
from radiokit.pipeline import run_pipeline
from radiokit.sinks import NullSink, SigMFRecorder
from radiokit.sources import RtlSdrSource, read_recording_info


def make(fake: FakeRtlSdr, **kw) -> RtlSdrSource:  # type: ignore[no-untyped-def]
    kw.setdefault("center_freq", 100e6)
    kw.setdefault("sample_rate", 2.4e6)
    return RtlSdrSource(sdr_factory=lambda: fake, **kw)


def test_configures_device() -> None:
    fake = FakeRtlSdr()
    with make(fake, gain=30, ppm=2, lo_offset_hz=250e3, direct_sampling=0) as src:
        calls = dict(fake.calls)
        assert calls["sample_rate"] == 2.4e6
        assert calls["ppm"] == 2
        assert calls["center_freq"] == 100.25e6  # hardware offset-tuned
        assert src.center_freq == 100e6  # stream still centered on the wanted frequency
        assert src.actual_gain_db == 29.7  # snapped to a valid R820T2 step
        assert src.tuner.startswith("R820T")
        assert src.info().gain_db == 29.7
        assert fake.bias_tee is False
    assert fake.closed


def test_ppm_zero_not_sent() -> None:
    fake = FakeRtlSdr()
    with make(fake):
        assert "ppm" not in dict(fake.calls)


def test_bias_tee_switched_off_on_close() -> None:
    fake = FakeRtlSdr()
    with make(fake, bias_tee=True):
        assert fake.bias_tee is True
    assert fake.bias_tee is False
    assert fake.calls[-1] == ("bias_tee", False)


def test_bias_tee_unsupported_is_an_error_only_when_requested() -> None:
    with make(FakeRtlSdr(support_bias_tee=False)):
        pass  # default off: tolerated
    fake = FakeRtlSdr(support_bias_tee=False)
    with pytest.raises(RuntimeError, match="rtl-sdr-blog"):
        make(fake, bias_tee=True).open()
    assert fake.closed


def test_stream_delivers_all_bytes_in_order() -> None:
    fake = FakeRtlSdr(max_callbacks=20)
    with make(fake) as src:
        blocks = list(src.stream(block_size=8192))
    assert len(blocks) == 20 and all(b.size == 8192 for b in blocks)
    raw = cf32_to_cu8(np.concatenate(blocks))
    assert np.array_equal(raw, (np.arange(raw.size) % 256).astype(np.uint8))
    assert src.stats.dropped_samples == 0
    assert src.stats.samples_delivered == 20 * 8192


def test_block_size_rounded_to_urb_multiple() -> None:
    with make(FakeRtlSdr(max_callbacks=1)) as src:
        (block,) = list(src.stream(block_size=1000))
    assert block.size == 8192  # 16 KiB URB = 8192 samples


def test_slow_consumer_drops_are_counted_and_reported(tmp_path: Path) -> None:
    fake = FakeRtlSdr(max_callbacks=200)
    src = make(fake, queue_blocks=4)
    rec = SigMFRecorder(tmp_path / "r", 2.4e6, 100e6)
    null = NullSink()

    def slow(_res) -> None:  # type: ignore[no-untyped-def]
        time.sleep(0.005)

    res = run_pipeline(src, [rec, null], block_size=8192, on_block=slow)
    produced = fake.callbacks_made * 8192
    assert res.dropped_samples > 0
    assert res.samples + res.dropped_samples == produced  # nothing unaccounted for
    assert src.stats.dropped_blocks * 8192 == res.dropped_samples
    assert null.dropped and sum(n for _, n in null.dropped) == res.dropped_samples
    ann = read_recording_info(tmp_path / "r").annotations
    assert {a["core:label"] for a in ann} == {"dropped_samples"}
    assert fake.closed


def test_breaking_out_cancels_reader() -> None:
    fake = FakeRtlSdr()  # endless
    src = make(fake)
    with src:
        gen = src.stream(8192)
        for i, _ in enumerate(gen):
            if i == 3:
                break
        gen.close()
        assert fake.cancelled.is_set()
        assert not src._streaming
    assert fake.closed


def test_keyboard_interrupt_cleans_up(tmp_path: Path) -> None:
    fake = FakeRtlSdr()
    src = make(fake, bias_tee=True)
    rec = SigMFRecorder(tmp_path / "k", 2.4e6, 100e6)
    count = {"n": 0}

    def interrupt(_res) -> None:  # type: ignore[no-untyped-def]
        count["n"] += 1
        if count["n"] == 3:
            raise KeyboardInterrupt

    res = run_pipeline(src, [rec], block_size=8192, on_block=interrupt)
    assert res.interrupted
    assert fake.cancelled.is_set() and fake.closed and fake.bias_tee is False
    assert read_recording_info(tmp_path / "k").num_samples == 3 * 8192


def test_device_error_propagates() -> None:
    with make(FakeRtlSdr(fail_after=2)) as src, pytest.raises(RuntimeError, match="read failed"):
        list(src.stream(8192))


def test_offset_tuning_moves_dc_spike() -> None:
    """With lo_offset the hardware DC spike (constant in raw data) appears at +offset."""

    class DcFake(FakeRtlSdr):
        def _make(self, nbytes):  # type: ignore[no-untyped-def]
            arr = np.full(nbytes, 140, dtype=np.uint8)  # pure DC offset
            import ctypes

            return (ctypes.c_ubyte * nbytes).from_buffer_copy(arr.tobytes())

    with make(DcFake(max_callbacks=4), lo_offset_hz=300e3) as src:
        x = np.concatenate(list(src.stream(65536)))
    spec = psd(x, 2.4e6, nfft=1024)
    assert spec.peak()[0] == pytest.approx(300e3, abs=spec.bin_hz)


def test_capture_and_tune() -> None:
    fake = FakeRtlSdr()
    with make(fake) as src:
        x = src.capture(1000, settle_samples=100)
        assert x.size == 1000
        src.tune(101e6)
        assert fake.calls[-1] == ("center_freq", 101e6)


def test_from_settings() -> None:
    s = RadioSettings(center_freq="433.92M", sample_rate="1.024M", gain=40, lo_offset_hz="300k")
    src = RtlSdrSource.from_settings(s, sdr_factory=FakeRtlSdr)
    assert src.lo_offset_hz == 300e3 and src.sample_rate == 1.024e6


def test_invalid_settings_rejected() -> None:
    with pytest.raises(ValueError):
        RtlSdrSource(100e6, sample_rate=500e3)
    with pytest.raises(ValueError):
        RtlSdrSource(100e6, lo_offset_hz=2e6)


def test_missing_library_error_is_helpful() -> None:
    try:
        load_rtlsdr()
    except LibrtlsdrUnavailableError as exc:
        assert "rtl-sdr-blog" in str(exc)
    else:
        pytest.skip("librtlsdr is installed on this machine")


# --- real hardware (run with: uv run pytest --hardware) -------------------------------------
@pytest.mark.hardware
def test_hw_device_listed() -> None:
    from radiokit.device import list_devices

    assert hardware_available()
    devs = list_devices()
    assert devs and devs[0].error is None
    assert devs[0].gains_db


@pytest.mark.hardware
def test_hw_stream_one_second_without_drops() -> None:
    null = NullSink()
    src = RtlSdrSource(100e6, 2.4e6, gain=20)
    res = run_pipeline(src, [null], duration_s=1.0)
    assert res.samples == 2_400_000
    assert res.dropped_samples == 0


@pytest.mark.hardware
def test_hw_record_sigmf(tmp_path: Path) -> None:
    src = RtlSdrSource(100e6, 2.048e6, gain=20)
    with src:
        rec = SigMFRecorder.from_source_info(tmp_path / "hw", src.info())
        run_pipeline(src, [rec], duration_s=0.5)
    info = read_recording_info(tmp_path / "hw")
    assert info.num_samples == 1_024_000 and info.datatype == "cu8"
