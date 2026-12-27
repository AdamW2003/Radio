"""RS41 weather balloons: error correction, frames, their contents and their signal.

An encoder and a decoder by the same author can share a mistake. So the frame, the calibration and
the expected results in ``rs41_vectors.py`` come from someone else's receiver and a real sonde.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import time
from functools import cache
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from radiokit.adsb.cpr import bearing_deg, distance_km
from radiokit.cli.main import app
from radiokit.config.presets import load_presets
from radiokit.decoders import create_decoder
from radiokit.dsp.types import ComplexArray
from radiokit.rs41 import Frame, FrameFinder, Reader, read_frame
from radiokit.rs41 import encoder as enc
from radiokit.rs41 import reedsolomon as rs
from radiokit.rs41.calibration import PIECE_BYTES, PIECES, Calibration, standard_pressure
from radiokit.rs41.framing import (
    HEADER,
    HEADER_SENT,
    LONG_FRAME,
    SHORT_FRAME,
    Block,
    build_frame,
    crc16,
    read_blocks,
    repair,
    scramble,
)
from radiokit.rs41.geodesy import elevation_deg, from_ecef, local_velocity, to_ecef
from radiokit.sinks import SigMFRecorder
from radiokit.sources.synthetic import (
    SimulatedSonde,
    SondeTraffic,
    SyntheticSource,
    default_scene,
    simulated_radio,
)
from rs41_vectors import (
    COUNTS,
    HUMIDITY,
    PRESSURE,
    RECEIVED,
    SENSOR_TEMPERATURE,
    TEMPERATURE,
    table,
)
from test_ui_optional import run as run_without_ui

SERIAL = "X9990001"
TABLE = enc.calibration_table(SERIAL, kind="RS41-SGP", freq=403.01e6)
NOON = dt.datetime(2026, 1, 1, 12)
PLACE = (50.5, 8.25, 12_345.0)


def frame(n: int = 1, *extra: Block, serial: str = SERIAL, long: bool = False) -> bytes:
    return build_frame(
        [
            enc.status_block(serial, n, TABLE),
            enc.gps_time_block(NOON),
            enc.position_block(*PLACE, speed_ms=20, track=100, climb_ms=5.5, satellites=9),
            *extra,
        ],
        long,
    )


# --- data from others ---------------------------------------------------------------------------


def real_frame() -> bytes:
    bits = np.unpackbits(np.frombuffer(RECEIVED, np.uint8)).reshape(-1, 8)
    return scramble(HEADER_SENT + np.packbits(bits, axis=1, bitorder="little").tobytes())


def test_a_frame_of_a_real_sonde() -> None:
    data = real_frame()
    assert repair(data) == (data, 0)
    assert [b.id for b in read_blocks(data)] == [0x79, 0x7A, 0x7C, 0x7D, 0x7B]
    r = read_frame(data)
    assert r is not None
    assert (r.serial, r.frame, r.encrypted, r.battery_v) == ("T1250448", 4856, False, 2.6)
    assert (r.time, r.time_scale) == ("2021-08-16T23:40:49.000", "GPS")
    assert (r.latitude, r.longitude, r.altitude_m) == (48.349275, 12.452784, 17246.8)
    # It rises as fast as balloons do, and moves as fast as the wind can be up there.
    assert (r.climb_ms, r.speed_ms, r.track, r.satellites) == (6.9, 14.5, 75.0, 11)


def test_a_damaged_frame_of_a_real_sonde() -> None:
    data = real_frame()
    # 24 bytes in a row are 12 in each codeword.
    damaged = data[:100] + bytes(b ^ 0x5A for b in data[100:124]) + data[124:]
    assert repair(damaged) == (data, 24)


def test_measurements_of_a_real_sonde() -> None:
    calibration = Calibration()
    assert calibration.temperature(COUNTS) is None
    for i in range(PIECES):
        calibration.add(i, table()[i * PIECE_BYTES : (i + 1) * PIECE_BYTES])
    pressure = calibration.pressure(COUNTS)
    assert pressure == pytest.approx(PRESSURE, abs=1e-2)
    assert calibration.temperature(COUNTS) == pytest.approx(TEMPERATURE, abs=1e-3)
    assert calibration.humidity_temperature(COUNTS) == pytest.approx(SENSOR_TEMPERATURE, abs=1e-3)
    assert calibration.humidity(COUNTS, pressure) == pytest.approx(HUMIDITY, abs=1.2e-2)
    assert (calibration.kind, calibration.kill_after_s) == ("RS41-SGP", 10_000)
    assert calibration.kill_countdown_s is None
    assert calibration.frequency == 405.1e6


def test_the_header_as_it_is_sent() -> None:
    assert bytes.fromhex("10B6CA11229612F8") == HEADER_SENT
    assert len(HEADER) == 8


# --- error correction and frames ----------------------------------------------------------------


@pytest.mark.parametrize("size", [132, 231])
def test_errors_are_corrected_up_to_twelve(size: int) -> None:
    rng = np.random.default_rng(size)
    for errors in range(13):
        data = rng.bytes(size)
        word = bytearray(rs.parity(data) + data)
        for i in rng.choice(len(word), errors, replace=False):
            word[i] ^= int(rng.integers(1, 256))
        assert rs.correct(bytes(word[24:]), bytes(word[:24])) == (data, rs.parity(data), errors)


def test_too_many_errors_are_noticed() -> None:
    rng = np.random.default_rng(3)
    wrong = 0
    for _ in range(200):
        data = rng.bytes(132)
        word = bytearray(rs.parity(data) + data)
        for i in rng.choice(len(word), 16, replace=False):
            word[i] ^= int(rng.integers(1, 256))
        wrong += rs.correct(bytes(word[24:]), bytes(word[:24])) is not None
    assert wrong == 0
    with pytest.raises(ValueError, match="too much"):
        rs.parity(bytes(232))


def test_one_bad_codeword_does_not_spoil_everything() -> None:
    good = frame()
    bad = bytearray(good)
    for i in range(0x65, 0x65 + 2 * 14, 2):  # 14 bytes of the second codeword
        bad[i] ^= 0xFF
    data, corrected = repair(bytes(bad))
    assert corrected is None
    # Blocks whose own checksum is right can still be used.
    assert [b.id for b in read_blocks(data)] == [0x79, 0x7B]
    assert read_frame(data) is not None
    assert read_frame(bytes(SHORT_FRAME)) is None


def test_frames_are_filled_up() -> None:
    for size in range(200, 256):
        data = build_frame([Block(0x7E, bytes(size))])
        assert len(data) == SHORT_FRAME
        assert repair(data) == (data, 0)
        assert [len(b.data) for b in read_blocks(data)] == [size]
    long = frame(1, enc.xdata_block("01" * 60), long=True)
    assert (len(long), long[0x38]) == (LONG_FRAME, 0xF0)
    assert repair(long) == (long, 0)
    with pytest.raises(ValueError, match="fit"):
        build_frame([Block(0x7E, bytes(255)), Block(0x7E, bytes(255))])


def test_a_wrong_length_does_not_lead_outside() -> None:
    data = bytearray(frame())
    data[0x3A] = 255  # the length of the first block
    assert all(crc16(b.data) for b in read_blocks(bytes(data)))
    data[0x3A] = 0
    read_blocks(bytes(data))
    rng = np.random.default_rng(1)
    for _ in range(300):
        assert read_frame(rng.bytes(SHORT_FRAME)) is None


# --- contents -----------------------------------------------------------------------------------


def read(*blocks: Block) -> object:
    report = read_frame(build_frame([enc.status_block(SERIAL, 7, TABLE), *blocks]))
    assert report is not None
    return report


def test_what_a_frame_says() -> None:
    r = read_frame(frame(77))
    assert r is not None
    assert (r.serial, r.frame, r.kind) == (SERIAL, 77, "RS41")
    assert (r.latitude, r.longitude) == (50.5, 8.25)
    assert r.altitude_m == pytest.approx(12_345, abs=0.1)
    assert (r.speed_ms, r.track, r.climb_ms, r.satellites) == (20, 100, 5.5, 9)
    assert r.time == "2026-01-01T12:00:00.000"
    # Nothing is made up for what wasn't sent.
    assert r.temperature_c is r.humidity is r.pressure_hpa is None
    assert r.kill_countdown_s is None
    assert r.xdata == ()


def test_the_newer_format() -> None:
    r = read(enc.position_and_time_block(NOON, *PLACE, 20, 100, -8), enc.satellites_block(14))
    assert (r.time, r.time_scale) == ("2026-01-01T12:00:00.000", "UTC")  # type: ignore[attr-defined]
    assert (r.latitude, r.climb_ms, r.satellites) == (50.5, -8, 14)  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "block",
    [
        enc.position_block(*PLACE, satellites=0),
        enc.position_block(*PLACE, satellites=3),
        enc.position_block(50.0, 8.0, 80_000.0),
        enc.position_block(50.0, 8.0, -4_000.0),
        Block(0x7B, bytes(18) + b"\x09\x00\x00"),
        Block(0x7B, b"\xff\xff\xff\x7f" * 3 + bytes(6) + b"\x09\x00\x00"),
        Block(0x7B, bytes(20)),
    ],
)
def test_impossible_positions(block: Block) -> None:
    r = read(block)
    assert r.latitude is r.longitude is r.altitude_m is None  # type: ignore[attr-defined]
    assert r.speed_ms is r.climb_ms is None  # type: ignore[attr-defined]


def test_impossible_speeds_and_times() -> None:
    r = read(enc.position_block(*PLACE, speed_ms=250), Block(0x7C, b"\xff" * 30))
    assert (r.latitude, r.speed_ms, r.climb_ms, r.time) == (50.5, None, None, None)  # type: ignore[attr-defined]
    r = read(enc.position_block(*PLACE))
    assert (r.speed_ms, r.track) == (0.0, None)  # type: ignore[attr-defined]
    broken = bytearray(enc.position_and_time_block(NOON, *PLACE).data)
    broken[20] = 13  # the month
    assert read(Block(0x82, bytes(broken))).time is None  # type: ignore[attr-defined]


@pytest.mark.parametrize("serial", ["x9990001", "X999 001", "<b>12345", "\0" * 8])
def test_a_serial_number_that_is_none(serial: str) -> None:
    assert read_frame(frame(serial=serial)) is None


def test_text_of_instruments_is_untrusted() -> None:
    r = read(Block(0x7E, b"\x00<b>\xff\x1b[2J\x00"), *[enc.xdata_block("05")] * 9)
    assert r.xdata == ("<b>??[2J", "05", "05", "05")  # type: ignore[attr-defined]
    assert read(Block(0x7E, b"\x00")).xdata == ()  # type: ignore[attr-defined]


def test_an_encrypted_sonde() -> None:
    data = build_frame([enc.status_block(SERIAL, 7, TABLE, encrypted=True), enc.encrypted_block(1)])
    r = Reader().read(data)
    assert r is not None
    assert (r.serial, r.encrypted, r.kind, r.battery_v) == (SERIAL, True, "RS41-SGM", 2.9)
    assert r.latitude is r.temperature_c is r.time is None


def test_measurements_appear_with_the_calibration() -> None:
    reader = Reader()
    counts = enc.with_pressure(enc.counts_for(-41.0, 33.0), 250.0)
    seen: dict[str, int] = {}
    for n in range(PIECES):
        r = reader.read(frame(n, enc.measurements_block(counts)))
        assert r is not None and r.calibration == n + 1
        for name in ("set_frequency", "temperature_c", "kind", "pressure_hpa", "humidity"):
            value = getattr(r, name)
            if value is not None and value != "RS41":
                seen.setdefault(name, n)
    assert (r.temperature_c, r.humidity, r.pressure_hpa) == (-41.0, 33.0, 250.0)
    assert (r.kind, r.set_frequency, r.kill_after_s) == ("RS41-SGP", 403.01e6, 30_600)
    assert seen == {
        "set_frequency": 0, "temperature_c": 7, "kind": 34, "pressure_hpa": 42, "humidity": 46,
    }  # fmt: skip
    # Another sonde has a calibration of its own.
    other = reader.read(frame(0, enc.measurements_block(counts), serial="X9990002"))
    assert other is not None and other.temperature_c is None


def test_the_timer_runs_after_the_burst() -> None:
    running = enc.calibration_table(SERIAL, kill_countdown_s=1234)
    r = Reader().read(build_frame([enc.status_block(SERIAL, 50, running, descending=True)]))
    assert r is not None
    assert (r.kill_countdown_s, r.descending) == (1234, True)


def test_calibrations_are_bounded() -> None:
    reader = Reader()
    for i in range(300):
        reader.read(frame(serial=f"X{i:07d}"))
    assert len(reader._calibrations) == 100


def test_a_broken_calibration() -> None:
    calibration = Calibration()
    calibration.add(51, bytes(16))
    calibration.add(-1, bytes(16))
    calibration.add(0, bytes(15))
    assert calibration.received == 0
    for content in (b"\xff", b"\x00", b"\x7f", b"\x42"):
        for i in range(PIECES):
            calibration.add(i, content * 16)
        for value in (
            calibration.temperature(COUNTS),
            calibration.pressure(COUNTS),
            calibration.humidity(COUNTS, 500),
        ):
            assert value is None or math.isfinite(value)
        assert calibration.kind is None


# --- places -------------------------------------------------------------------------------------


def test_places() -> None:
    assert to_ecef(0, 0, 0) == pytest.approx((6378137.0, 0, 0))
    assert to_ecef(90, 0, 0)[2] == pytest.approx(6356752.314, abs=1e-3)
    for place in ((50.5, 8.25, 31_000), (-33.9, 151.2, 0), (0, -180, 40_000), (89.9999, 10, 100)):
        lat, lon, height = from_ecef(*to_ecef(*place))
        assert (lat, height) == (pytest.approx(place[0]), pytest.approx(place[2], abs=1e-3))
        assert abs(lon) == pytest.approx(abs(place[1]))
    assert from_ecef(0, 0, 6356852.314)[2] == pytest.approx(100, abs=1e-3)


def test_the_same_as_another_program() -> None:
    """Skyfield, which the satellites use, has its own formulas."""
    pytest.importorskip("skyfield")
    from skyfield.api import wgs84

    x, y, z = wgs84.latlon(48.35, 12.45, elevation_m=17_000).itrs_xyz.m
    assert to_ecef(48.35, 12.45, 17_000) == pytest.approx((x, y, z), abs=1e-3)


def test_directions() -> None:
    assert local_velocity(0, 0, (1, 2, 3)) == pytest.approx((2, 3, 1))
    assert local_velocity(90, 0, (0, 0, 1)) == pytest.approx((0, 0, 1))
    here = (50.0, 8.0, 100.0)
    assert elevation_deg(here, (50.0, 8.0, 10_000.0)) == pytest.approx(90)
    # 30 km up and about 111 km away: atan(30 / 111), and half a degree less on a round Earth.
    assert elevation_deg(here, (51.0, 8.0, 30_100.0)) == pytest.approx(14.6, abs=0.1)
    assert elevation_deg(here, (55.0, 8.0, 100.0)) < 0


def test_standard_atmosphere() -> None:
    """From the tables of the U.S. Standard Atmosphere, 1976."""
    for altitude, hpa in ((0, 1013.25), (5000, 540.48), (15_000, 121.11), (30_000, 11.970)):
        assert standard_pressure(altitude) == pytest.approx(hpa, rel=1e-3)
    assert standard_pressure(40_000) == pytest.approx(2.8714, rel=1e-3)


# --- signal -------------------------------------------------------------------------------------

FS = 240_000


def scene(
    sent: list[tuple[float, float, bytes]],
    *,
    seconds: float = 0,
    rate: int = FS,
    snr_db: float | None = 25.0,
    seed: int = 1,
) -> ComplexArray:
    """Frames, each with the time and frequency at which it is sent. The SNR is in 5 kHz."""
    n = round((seconds or max(t for t, _, _ in sent) + 1.2) * rate)
    out = np.zeros(n, complex)
    for at_s, freq, data in sent:
        x, at = enc.modulate(data, rate), round(at_s * rate)
        x = x[: n - at]
        out[at : at + x.size] += x * np.exp(2j * np.pi * freq * np.arange(x.size) / rate)
    if snr_db is not None:
        rng = np.random.default_rng(seed)
        noise = rng.standard_normal(n) + 1j * rng.standard_normal(n)
        out += np.sqrt(10 ** (-snr_db / 10) * rate / 5e3 / 2) * noise
    return (0.1 * out).astype(np.complex64)


def find(
    iq: ComplexArray, block: int = 65_536, rate: int = FS, center: float = 403e6
) -> list[Frame]:
    finder = FrameFinder(rate, center)
    out = [f for i in range(0, iq.size, block) for f in finder.process(iq[i : i + block])]
    return out + finder.flush()


@pytest.mark.parametrize("long", [False, True])
def test_one_frame(long: bool) -> None:
    data = frame(5, long=long)
    (found,) = find(scene([(0.1, 20e3, data)]))
    assert (found.data, found.corrected) == (data, 0)
    # The header comes after a preamble of 320 bits.
    assert found.sample_index / FS == pytest.approx(0.1 + 320 / 4800, abs=1e-4)
    assert found.freq == pytest.approx(403.02e6, abs=30)
    assert found.signal_db == pytest.approx(-20, abs=0.5)


def test_blocks_do_not_matter() -> None:
    sent = [(0.1 + i, 20e3, frame(i, long=i % 2 == 1)) for i in range(4)]
    sent += [(0.3 + i, -31e3, frame(i, serial="X9990002")) for i in range(4)]
    iq = scene(sent, snr_db=8)
    whole = find(iq, iq.size)
    assert len(whole) == 8
    for block in (977, 24_000, 100_003):
        assert find(iq, block) == whole
    rng = np.random.default_rng(1)
    finder, out, at = FrameFinder(FS, 403e6), [], 0
    while at < iq.size:
        size = int(rng.integers(1, 60_000))
        out += finder.process(iq[at : at + size])
        at += size
    assert out + finder.flush() == whole


def test_any_start() -> None:
    """Also across the places where the input is cut into pieces."""
    for at in (0.0, 0.0513, 0.71, 0.9333, 0.98):
        sent = [(at + i, 20e3, frame(i)) for i in range(3)]
        found = [f.data for f in find(scene(sent))]
        # The first can be missed if hardly any of it is in the first second.
        assert found[-2:] == [data for _, _, data in sent[1:]]


@pytest.mark.parametrize("offset", [-4000, -1300, 777, 3000])
def test_any_frequency(offset: int) -> None:
    (found,) = find(scene([(0.2, 50e3 + offset, frame())], snr_db=12))
    assert found.corrected is not None
    assert found.freq == pytest.approx(403.05e6 + offset, abs=60)


def test_the_frequency_may_drift() -> None:
    sent = [(0.1 + i, 20e3 + 400 * i, frame(i)) for i in range(20)]
    found = find(scene(sent, snr_db=15))
    assert [f.data for f in found] == [data for _, _, data in sent]
    assert found[-1].freq == pytest.approx(403.0276e6, abs=60)


def test_two_at_once_and_a_strong_one_next_to_a_weak_one() -> None:
    a = [(0.1 + i, -40e3, frame(i, serial="X9990001")) for i in range(3)]
    b = [(0.1 + i, -25e3, frame(i, serial="X9990002")) for i in range(3)]
    found = find(scene(a + b))
    assert sorted(f.data for f in found) == sorted(data for _, _, data in a + b)
    iq = 10 * scene(a, snr_db=None) + scene(b, snr_db=20)  # 20 dB
    found = find(iq)
    assert sorted(f.data for f in found) == sorted(data for _, _, data in a + b)


def test_sensitivity_and_errors() -> None:
    """About 9 dB more energy per bit than noise per Hz are needed."""
    sent = [(0.1 + i, 20e3, frame(i)) for i in range(25)]
    share, corrected = {}, {}
    for snr in (7.0, 9.0, 11.0):
        found = find(scene(sent, snr_db=snr, seed=int(snr)))
        good = [f for f in found if f.corrected is not None]
        assert {f.data for f in good} <= {data for _, _, data in sent}
        share[snr] = len(good) / len(sent)
        corrected[snr] = np.mean([f.corrected for f in good]) if good else 0
    assert share[7.0] < 0.5
    assert share[9.0] == share[11.0] == 1
    assert corrected[9.0] > corrected[11.0]


def test_too_weak_to_read_but_there() -> None:
    sent = [(0.1 + i, 20e3, frame(i)) for i in range(8)]
    found = find(scene(sent, snr_db=6.5))
    assert len([f for f in found if f.corrected is None]) > 1
    reports = [read_frame(f.data) for f in found]
    assert {r.serial for r in reports if r} <= {SERIAL}


def test_noise_and_other_signals() -> None:
    rng = np.random.default_rng(5)
    noise = rng.standard_normal(12 * FS) + 1j * rng.standard_normal(12 * FS)
    assert find((0.1 * noise).astype(np.complex64)) == []
    assert find(np.zeros(2 * FS, np.complex64)) == []
    t = np.arange(4 * FS) / FS
    voice = np.exp(2j * np.pi * 30e3 * t + 5j * np.sin(2 * np.pi * 700 * t))
    assert find((voice + 0.05 * noise[: t.size]).astype(np.complex64)) == []


def test_the_dc_spike_and_carriers() -> None:
    sent = [(0.1 + i, 20e3, frame(i)) for i in range(3)]
    iq = scene(sent, snr_db=15)
    t = np.arange(iq.size) / FS
    carrier = np.exp(2j * np.pi * 70e3 * t).astype(np.complex64)
    finder = FrameFinder(FS, 403e6)
    assert len(finder.process(iq + 1 + carrier) + finder.flush()) == 3
    finder.reset()
    finder.process(iq + 1 + carrier)
    # Lines don't count as signals.
    assert [round(s.freq / 1e4) for s in finder.signals] == [40302]


def test_only_where_sondes_transmit() -> None:
    iq = scene([(0.1, 20e3, frame())])
    assert len(find(iq, center=400.15e6)) == 1
    assert len(find(iq, center=400.10e6)) == 0
    # The recording may be labelled with another frequency, or none.
    assert len(find(iq, center=0.0)) == 1


def test_lost_samples() -> None:
    iq = scene([(0.1 + i, 20e3, frame(i)) for i in range(4)])
    finder = FrameFinder(FS, 403e6)
    cut = round(1.4 * FS)  # in the middle of the second frame
    out = finder.process(iq[:cut])
    finder.skip(FS // 2)
    out += finder.process(iq[cut + FS // 2 :]) + finder.flush()
    assert [f.data for f in out if f.corrected is not None] == [frame(0), frame(2), frame(3)]
    assert out[-1].sample_index / FS == pytest.approx(3.1 + 320 / 4800, abs=1e-3)


@pytest.mark.parametrize("rate", [20_000, 22_050, 250_000, 1_024_000])
def test_other_rates(rate: int) -> None:
    sent = [(0.1, 2e3, frame(3))]
    (found,) = find(scene(sent, rate=rate, snr_db=12), rate=rate)
    assert found.data == sent[0][2]
    assert found.freq == pytest.approx(403.002e6, abs=60)


def test_a_rate_that_is_too_low() -> None:
    with pytest.raises(ValueError, match="needs"):
        create_decoder("rs41", 16_000)
    with pytest.raises(ValueError, match="needs"):
        FrameFinder(16_000)


def test_receivers_are_bounded() -> None:
    rng = np.random.default_rng(2)
    n = 2_400_000
    x = np.zeros(n, complex)
    # Sixty signals of the right width.
    for i in range(60):
        parts = np.zeros(n, complex)
        at = round(-1e6 + 32e3 * i)
        parts[np.arange(at - 2400, at + 2400) % n] = rng.standard_normal(4800) * 100
        x += np.fft.ifft(parts) * n / 1e5
    x += rng.standard_normal(n) + 1j * rng.standard_normal(n)
    finder = FrameFinder(2.4e6, 403e6)
    for _ in range(3):
        finder.process(x.astype(np.complex64))
    assert len(finder._receivers) <= 24
    assert len(finder.signals) <= 24


def test_wavering_lines_do_not_take_the_place_of_a_sonde() -> None:
    """A comb as heard with a real antenna: lines every 33 kHz, stronger than the sonde."""
    rate, seconds = 1_200_000, 5
    rng = np.random.default_rng(3)
    sent = [(0.1 + i, 16e3, frame(i)) for i in range(4)]
    iq = scene(sent, seconds=seconds, rate=rate, snr_db=12)
    # They waver by some hundred Hz, together.
    knots = rng.standard_normal(seconds * 200 + 1) * 250
    wobble = np.interp(np.arange(iq.size) / rate, np.arange(knots.size) / 200, knots)
    comb = np.zeros(iq.size, complex)
    for i in range(-16, 17):
        if i:
            comb += np.exp(2j * np.pi * (np.cumsum(33e3 * i + wobble) / rate + rng.random()))
    finder = FrameFinder(rate, 403e6)
    found = finder.process(iq + (0.06 * comb).astype(np.complex64))
    assert len(finder._receivers) == 24  # the lines have all the others
    assert [round(s.freq / 1e3) for s in finder.signals] == [403_016]
    assert len(found) >= 3


# --- decoder, command and simulation ------------------------------------------------------------


def test_decoder() -> None:
    decoder = create_decoder("rs41", FS, center_freq=403e6)
    found = decoder.process(scene([(0.1, 20e3, frame(9))])) + decoder.flush()
    assert len(found) == 1
    fields = found[0].fields
    assert (fields["serial"], fields["frame"], fields["corrected"]) == (SERIAL, 9, 0)
    assert "50.50000, 8.25000  12345 m  +5.5 m/s" in found[0].summary
    json.dumps(fields)


def test_it_works_without_the_ui_packages() -> None:
    result = run_without_ui("decode", "rs41", "--simulate", "-t", "2s", "--json")
    assert result.returncode == 0, result.stderr
    assert '"serial": "X0000001"' in result.stdout


def sondes() -> list[SimulatedSonde]:
    return [e.sonde for e in default_scene() if isinstance(e, SondeTraffic)]


@cache
def traffic() -> ComplexArray:
    source = simulated_radio(load_presets()["rs41"].radio, realtime=False)
    return source.generate(round(3.5 * 2.4e6))


def test_every_simulated_frame_is_decoded() -> None:
    frames = find(traffic(), rate=2_400_000, center=403.65e6)
    # The last ones end after the recording.
    frames = [f for f in frames if f.corrected is not None]
    sent = {(s.frame(n), round(s.freq)) for s in sondes()[:3] for n in range(3)}
    # As a dongle does, this one adds noise, a DC spike and the steps of its 8 bits.
    assert {(f.data, round(f.freq, -4)) for f in frames} == {
        (data, round(freq, -4)) for data, freq in sent
    }
    reports = [read_frame(f.data) for f in frames]
    # No real serial number begins with X000.
    assert all(r is not None and r.serial.startswith("X000000") for r in reports)
    assert {r.encrypted for r in reports if r} == {True, False}
    assert any(r.xdata for r in reports if r)


def test_simulated_flight() -> None:
    sonde = sondes()[1]
    # It bursts within a minute.
    assert 0 < sonde.burst_s - sonde.begin_s < 60
    before, after = sonde.frame(40), sonde.frame(60)
    assert before and after
    a, b = read_frame(before), read_frame(after)
    assert a and b and a.climb_ms and b.climb_ms
    assert a.climb_ms > 4 and b.climb_ms < -30
    assert not a.descending and b.descending
    # What it says about its speed agrees with where it is.
    for age in (100.0, 5000.0, sonde.burst_s + 100, sonde.burst_s + 1500):
        change = (sonde.altitude(age + 1) - sonde.altitude(age - 1)) / 2
        assert change == pytest.approx(sonde.climb(age), rel=0.02)
        p, q = sonde.position(age), sonde.position(age + 10)
        assert distance_km(p, q) * 100 == pytest.approx(sonde.speed(age + 5), rel=0.02)
        assert abs((bearing_deg(p, q) - sonde.course(age + 5) + 180) % 360 - 180) < 1
    # It lands, is silent, and another one is launched.
    assert sonde.altitude(sonde.burst_s + 4000) == 0
    assert sonde.frame(round(sonde.burst_s - sonde.begin_s) + 4000) is None
    again = sonde.frame(sonde._FLIGHT_S - round(sonde.begin_s) + 100)
    assert again is not None
    report = read_frame(again)
    assert report is not None and report.serial == "X0010002"


def test_simulated_signal_does_not_depend_on_blocks() -> None:
    def make(size: int) -> np.ndarray:
        s = SyntheticSource(FS, 402.7e6, default_scene(), num_samples=300_000)
        return np.concatenate(list(s.stream(size)))

    whole = make(300_000)
    assert np.abs(whole).max() > 0.004
    for size in (977, 8192):
        np.testing.assert_array_equal(make(size), whole)


def test_the_decoder_keeps_up() -> None:
    """Far from the limit even on a slow computer: here it takes a tenth of the time."""
    iq = traffic()
    finder = FrameFinder(2.4e6, 403.65e6)
    t0 = time.perf_counter()
    for i in range(0, iq.size, 32_768):
        finder.process(iq[i : i + 32_768])
    assert time.perf_counter() - t0 < 1.75


def test_decode_command(tmp_path: Path) -> None:
    source = simulated_radio(load_presets()["rs41"].radio, realtime=False)
    path = f"{tmp_path}/sky"
    with SigMFRecorder.from_source_info(path, source.info()) as rec:
        rec.write(traffic())

    def run(*options: str) -> str:
        result = CliRunner().invoke(app, ["decode", "rs41", *options])
        assert result.exit_code == 0, result.output
        return result.stdout

    file = ("--file", f"{path}.sigmf-meta")
    found = [json.loads(line) for line in run(*file, "--json").splitlines()]
    assert {d["fields"]["serial"] for d in found} == {"X0000001", "X0000002", "X0000003"}
    assert found[0]["fields"]["temperature_c"] is None
    assert found[0]["fields"]["frequency"] == pytest.approx(402.7e6, abs=100)
    text = run(*file)
    assert "encrypted, nothing can be read" in text and "XDATA 0501" in text
