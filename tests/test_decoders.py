"""Decoder plugin system and the example OOK decoder."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import metadata

import numpy as np
import pytest

from conftest import SAMPLES_DIR
from radiokit.decoders import (
    Decoder,
    Detection,
    OokDecoder,
    available_decoders,
    create_decoder,
    get_decoder,
    register_decoder,
)
from radiokit.decoders import base as decoder_base
from radiokit.decoders.ook import bits_to_hex, split_classes
from radiokit.pipeline import DecoderSink, run_pipeline
from radiokit.sources import Emitter, FileSource, OokPwm, SyntheticSource

PAYLOAD = "101100111000111100001010"


def decode_all(decoder: Decoder, x: np.ndarray, chunk: int = 10_000) -> list[Detection]:
    out: list[Detection] = []
    for i in range(0, x.size, chunk):
        out += decoder.process(x[i : i + chunk])
    return out + decoder.flush()


@dataclass
class OokPpm(Emitter):
    """Equal pulses; a 0 is followed by a short gap, a 1 by a long gap."""

    freq: float
    bits: str = "1100101011110000"
    pulse_us: float = 400.0
    short_gap_us: float = 600.0
    long_gap_us: float = 1800.0
    start_s: float = 0.01
    power_dbfs: float = -20.0

    def baseband(self, t: np.ndarray) -> np.ndarray:
        on = np.zeros(t.size, dtype=bool)
        t0 = self.start_s
        for b in self.bits:
            on |= (t >= t0) & (t < t0 + self.pulse_us * 1e-6)
            t0 += (self.pulse_us + (self.long_gap_us if b == "1" else self.short_gap_us)) * 1e-6
        on |= (t >= t0) & (t < t0 + self.pulse_us * 1e-6)  # closing pulse
        return on.astype(np.complex128)


# --- helpers ----------------------------------------------------------------------------------
def test_split_classes() -> None:
    assert split_classes([250, 260, 740, 760, 255]) == (
        [255.0, 750.0],
        pytest.approx((260 * 740) ** 0.5),
    )
    centers, thr = split_classes([500, 510, 490])
    assert thr is None and centers == [500.0]
    assert split_classes([]) == ([], None)


def test_bits_to_hex() -> None:
    assert bits_to_hex(PAYLOAD) == "b38f0a"
    assert bits_to_hex("101") == "a"
    assert bits_to_hex("") == ""


# --- registry ---------------------------------------------------------------------------------
def test_registry_lists_builtin() -> None:
    decs = available_decoders()
    assert decs["ook"] is OokDecoder
    assert "min_snr_db" in OokDecoder.option_help()
    with pytest.raises(KeyError, match="available"):
        get_decoder("nope")


def test_register_custom_decoder_and_duplicate_name() -> None:
    @register_decoder
    class Counter(Decoder):
        name = "test_counter"

        def process(self, iq):  # type: ignore[no-untyped-def]
            return [Detection(self.name, 0, 0.0, f"{iq.size} samples")]

    d = create_decoder("test_counter", 1e6)
    assert d.process(np.zeros(5, np.complex64))[0].summary == "5 samples"
    with pytest.raises(ValueError, match="already used"):

        @register_decoder
        class Clash(Decoder):
            name = "test_counter"

            def process(self, iq):  # type: ignore[no-untyped-def]
                return []

    decoder_base._REGISTRY.pop("test_counter")


def test_entry_point_plugins_are_loaded(monkeypatch: pytest.MonkeyPatch) -> None:
    class PluginDecoder(Decoder):
        name = "from_plugin"

        def process(self, iq):  # type: ignore[no-untyped-def]
            return []

    class FakeEP:
        name = "from_plugin"

        def load(self) -> type[Decoder]:
            return PluginDecoder

    class BrokenEP:
        name = "broken"

        def load(self) -> type[Decoder]:
            raise ImportError("missing dependency")

    monkeypatch.setattr(metadata, "entry_points", lambda group: [FakeEP(), BrokenEP()])
    monkeypatch.setattr(decoder_base, "_entry_points_loaded", False)
    try:
        assert available_decoders()["from_plugin"] is PluginDecoder  # broken one only warns
    finally:
        decoder_base._REGISTRY.pop("from_plugin", None)


def test_min_sample_rate_enforced() -> None:
    with pytest.raises(ValueError, match="needs"):
        OokDecoder(10e3)


# --- OOK decoding -----------------------------------------------------------------------------
def test_committed_sample_decodes_exactly() -> None:
    src = FileSource(SAMPLES_DIR / "ism433_ook_synthetic.sigmf-meta")
    sink = DecoderSink(OokDecoder(src.sample_rate))
    run_pipeline(src, [sink], block_size=8192)
    dets = sink.detections
    assert len(dets) == 3
    for d, t in zip(dets, (0.02, 0.10, 0.18), strict=True):
        assert d.fields["modulation"] == "PWM"
        assert d.fields["rows"] == [PAYLOAD]
        assert d.fields["hex"] == ["b38f0a"]
        assert d.time_s == pytest.approx(t, abs=50e-6)
        short, long_ = d.fields["pulse_us"]
        assert short == pytest.approx(250, abs=25) and long_ == pytest.approx(750, abs=25)
        assert d.fields["snr_db"] > 12
    assert dets[0].to_dict()["fields"]["pulses"] == 24


def _ook_capture(rate: float = 1.024e6, lo_offset: float = 0.0, **kw) -> np.ndarray:  # type: ignore[no-untyped-def]
    em = OokPwm(433.92e6, bits=PAYLOAD, interval_s=0.06, start_s=0.01, repeats=2, **kw)
    src = SyntheticSource(rate, 433.92e6, [em], noise_dbfs=-42, emulate_rtlsdr=True,
                          lo_offset_hz=lo_offset, seed=5)  # fmt: skip
    return src.capture(int(rate * 0.15))


def test_chunk_invariance() -> None:
    x = _ook_capture(250e3)
    ref = [d.to_dict() for d in decode_all(OokDecoder(250e3), x, chunk=x.size)]
    assert len(ref) == 2
    for chunk in (1, 777, 4096, 33_333):
        if chunk == 1:
            x_small = x[:40_000]  # per-sample feeding is slow; check a prefix
            want = [d.to_dict() for d in decode_all(OokDecoder(250e3), x_small, x_small.size)]
            got = [d.to_dict() for d in decode_all(OokDecoder(250e3), x_small, 997)]
            assert got == want
            continue
        assert [d.to_dict() for d in decode_all(OokDecoder(250e3), x, chunk)] == ref


def test_offset_tuned_capture_with_channel_filter() -> None:
    """Like the ism_433 preset: DC spike moved to +300 kHz and filtered out."""
    x = _ook_capture(1.024e6, lo_offset=300e3)
    dets = decode_all(OokDecoder(1.024e6, bandwidth_hz=200e3), x)
    assert [d.fields["rows"] for d in dets] == [[PAYLOAD], [PAYLOAD]]


def test_signal_at_offset() -> None:
    em = OokPwm(434.0e6, bits=PAYLOAD, repeats=1)
    x = SyntheticSource(1.024e6, 433.92e6, [em], noise_dbfs=-42).capture(60_000)
    dec = OokDecoder(1.024e6, offset_hz=80e3, bandwidth_hz=100e3)
    assert decode_all(dec, x)[0].fields["hex"] == ["b38f0a"]


def test_ppm_decoding() -> None:
    em = OokPpm(433.92e6)
    x = SyntheticSource(250e3, 433.92e6, [em], noise_dbfs=-45).capture(int(250e3 * 0.06))
    (det,) = decode_all(OokDecoder(250e3), x)
    assert det.fields["modulation"] == "PPM"
    assert det.fields["rows"] == [em.bits]


def test_repeated_rows_within_one_transmission() -> None:
    # 400 µs bits, 2.5 ms gap between repeats: shorter than the 5 ms reset → one packet,
    # but longer than 4 bit periods → separate rows.
    em = OokPwm(433.92e6, bits="11010010", short_us=100, long_us=300, bit_us=400,
                interval_s=8 * 400e-6 + 2.5e-3, repeats=3, start_s=0.002)  # fmt: skip
    x = SyntheticSource(250e3, 433.92e6, [em], noise_dbfs=-45).capture(int(250e3 * 0.04))
    (det,) = decode_all(OokDecoder(250e3), x)
    assert det.fields["rows"] == ["11010010"] * 3


@pytest.mark.parametrize("rate", [250e3, 1.024e6, 2.4e6])
def test_noise_only_gives_no_detections(rate: float) -> None:
    x = SyntheticSource(rate, 433.92e6, [], noise_dbfs=-40, emulate_rtlsdr=True,
                        seed=11).capture(int(rate * 0.5))  # fmt: skip
    assert decode_all(OokDecoder(rate), x, 65536) == []


def test_steady_carrier_is_not_a_packet() -> None:
    from radiokit.sources import Tone

    x = SyntheticSource(250e3, 433.92e6, [Tone(433.95e6)], noise_dbfs=-45).capture(100_000)
    assert decode_all(OokDecoder(250e3, max_pulse_us=50_000), x) == []
