"""ADS-B: messages, positions, finding them in IQ, and the simulated traffic."""

from __future__ import annotations

import json
import math
import subprocess
import time
from functools import cache
from itertools import pairwise

import numpy as np
import pytest
from typer.testing import CliRunner

from radiokit.adsb import Message, MessageFinder, crc24, parse_message
from radiokit.adsb import encoder as enc
from radiokit.adsb.cpr import (
    Cpr,
    bearing_deg,
    decode_near,
    decode_pair,
    decode_surface_pair,
    distance_km,
    encode,
    longitude_zones,
)
from radiokit.adsb.message import decode_altitude
from radiokit.cli.main import app
from radiokit.config import RadioSettings
from radiokit.config.presets import load_presets
from radiokit.decoders import AdsbDecoder, Detection, available_decoders, create_decoder
from radiokit.dsp.types import ComplexArray
from radiokit.pipeline import DecoderSink
from radiokit.sinks import SigMFRecorder
from radiokit.sources.synthetic import (
    AdsbTraffic,
    SimulatedAircraft,
    SyntheticSource,
    default_scene,
    simulated_radio,
)
from test_ui_optional import run as run_without_ui

FS = 2e6
CALLSIGN = "8D4840D6202CC371C32CE0576098"
EVEN = "8D40621D58C382D690C8AC2863A7"
ODD = "8D40621D58C386435CC412692AD6"
GROUND_SPEED = "8D485020994409940838175B284F"
AIRSPEED = "8DA05F219B06B6AF189400CBC33F"
SAMPLES = (CALLSIGN, EVEN, ODD, GROUND_SPEED, AIRSPEED)


def parse(message: str) -> Message:
    m = parse_message(bytes.fromhex(message))
    assert m is not None
    return m


def cpr(message: str) -> Cpr:
    c = parse(message).cpr
    assert c is not None
    return c


# -- messages ------------------------------------------------------------------------------------
def test_checksum() -> None:
    for text in SAMPLES:
        data = bytes.fromhex(text)
        assert crc24(data) == 0
        assert crc24(data[:11]) == int.from_bytes(data[11:], "big")
        for bit in range(112):
            wrong = (int(text, 16) ^ 1 << bit).to_bytes(14, "big")
            assert crc24(wrong) != 0


def test_known_messages() -> None:
    m = parse(CALLSIGN)
    assert (m.icao, m.kind, m.callsign) == ("4840D6", "identification", "KLM1023")
    m = parse(EVEN)
    assert (m.icao, m.kind, m.altitude_ft) == ("40621D", "position", 38000)
    m = parse(GROUND_SPEED)
    assert (m.speed_kt, m.speed_type) == (159.2, "ground")
    assert (m.track_deg, m.track_type, m.vertical_rate_fpm) == (182.88, "track", -832)
    m = parse(AIRSPEED)
    assert (m.speed_kt, m.speed_type) == (375, "true")
    assert (m.track_deg, m.track_type, m.vertical_rate_fpm) == (243.98, "heading", -2304)


def test_unknown_values_are_none_not_zero() -> None:
    velocity = parse_message(enc.with_crc(1, 19 << 51 | 1 << 48))
    assert velocity is not None
    assert (velocity.speed_kt, velocity.track_deg, velocity.vertical_rate_fpm) == (None,) * 3
    airspeed = parse_message(enc.with_crc(1, 19 << 51 | 3 << 48))
    assert airspeed is not None
    assert (airspeed.speed_kt, airspeed.track_deg, airspeed.speed_type) == (None,) * 3
    position = parse_message(enc.with_crc(1, 11 << 51))
    assert position is not None
    assert position.altitude_ft is None
    # Standing still is known, and has no direction.
    still = parse_message(enc.velocity_message(1, 0, 0, 0))
    assert still is not None
    assert (still.speed_kt, still.track_deg, still.vertical_rate_fpm) == (0, None, 0)


def test_supersonic_velocity_counts_in_steps_of_four() -> None:
    me = 19 << 51 | 2 << 48 | 101 << 32 | 1 << 21
    m = parse_message(enc.with_crc(1, me))
    assert m is not None
    assert (m.speed_kt, m.track_deg) == (400, 90)


def test_surface_speed_and_track() -> None:
    me = 7 << 51 | 39 << 44 | 1 << 43 | 32 << 36
    m = parse_message(enc.with_crc(1, me))
    assert m is not None
    assert (m.kind, m.speed_kt, m.track_deg, m.altitude_ft) == ("surface position", 15, 90, None)
    speeds = []
    for code in range(128):
        m = parse_message(enc.with_crc(1, 7 << 51 | code << 44))
        assert m is not None
        assert m.track_deg is None
        speeds.append(m.speed_kt)
    assert speeds[0] is None
    assert speeds[125:] == [None] * 3
    assert speeds[1:14] == [0, 0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875, 1, 1.25, 1.5, 1.75, 2]
    assert (speeds[93], speeds[94], speeds[108], speeds[109], speeds[124]) == (69, 70, 98, 100, 175)


def test_unreadable_callsigns_and_other_messages_are_ignored() -> None:
    m = parse_message(enc.with_crc(1, 4 << 51 | 0x1F << 42))
    assert m is not None
    assert m.callsign is None
    assert parse_message(enc.with_crc(1, 28 << 51)) is None  # nothing in it
    assert parse_message(enc.with_crc(1, 28 << 51 | 2 << 48)) is None  # about collision avoidance
    assert parse_message(enc.with_crc(1, 29 << 51)) is None  # an older layout
    assert parse_message(enc.with_crc(1, 4 << 51, df=11)) is None


def test_known_status_and_autopilot_messages() -> None:
    """Received ones, with the values that pyModeS's tests give for them."""
    m = parse("8DA2C1B6E112B600000000760759")
    assert (m.kind, m.squawk, m.emergency) == ("status", "6513", "none")
    m = parse("8DA05629EA21485CBF3F8CADAEEB")
    assert (m.kind, m.selected_altitude_ft, m.selected_by) == ("autopilot", 16992, "pilot")
    assert (m.pressure_hpa, m.selected_heading_deg) == (1012.8, 66.8)
    assert m.modes == (
        "autopilot",
        "vertical navigation",
        "lateral navigation",
        "collision avoidance",
    )
    assert parse(GROUND_SPEED).gnss_minus_baro_ft == 550
    assert parse(AIRSPEED).gnss_minus_baro_ft is None
    assert parse(CALLSIGN).category is None  # sent as "no information"


def test_status_messages() -> None:
    for squawk in ("7700", "0001", "1234", "4321", "7070"):
        m = parse_message(enc.status_message(1, squawk, 1))
        assert m is not None
        assert (m.squawk, m.emergency) == (squawk, "general")
    states = [parse_message(enc.status_message(1, "1000", n)) for n in range(8)]
    names = ["none", "general", "medical", "fuel", "radio", "unlawful", "downed", None]
    assert [m and m.emergency for m in states] == names
    unknown = parse_message(enc.with_crc(1, 28 << 51 | 1 << 48))
    assert unknown is not None
    assert (unknown.squawk, unknown.emergency) == (None, "none")


def test_autopilot_and_equipment_messages() -> None:
    m = parse_message(enc.autopilot_message(1, 32_000, 1013.6, 270, by_computer=True))
    assert m is not None
    assert (m.selected_altitude_ft, m.selected_by) == (32_000, "computer")
    assert (m.pressure_hpa, m.selected_heading_deg, m.accuracy_m) == (1013.6, 270, 30)
    assert m.modes == ("autopilot", "collision avoidance")
    unknown = parse_message(enc.with_crc(1, 29 << 51 | 1 << 49))
    assert unknown is not None
    assert (unknown.selected_altitude_ft, unknown.selected_by, unknown.modes) == (None,) * 3
    assert (unknown.pressure_hpa, unknown.selected_heading_deg) == (None, None)
    m = parse_message(enc.equipment_message(1, 2, 10))
    assert m is not None
    assert (m.kind, m.adsb_version, m.accuracy_m) == ("equipment", 2, 10)
    m = parse_message(enc.equipment_message(1, 0, 10))
    assert m is not None
    assert (m.adsb_version, m.accuracy_m) == (0, None)  # these bits meant something else then


def test_categories() -> None:
    for category in ("A1", "A7", "B2", "C3", "D1"):
        m = parse_message(enc.identification_message(1, "TEST1", category))
        assert m is not None
        assert (m.callsign, m.category) == ("TEST1", category)


def test_difference_between_the_two_altitudes() -> None:
    for feet in (0, 25, -350, 3100):
        m = parse_message(enc.velocity_message(1, 300, 45, 640, feet))
        assert m is not None
        assert (m.gnss_minus_baro_ft, m.vertical_rate_fpm) == (feet, 640)
    m = parse_message(enc.velocity_message(1, 300, 45, 640, 3150))  # as much as fits, or more
    assert m is not None
    assert m.gnss_minus_baro_ft is None


def test_df18_only_where_it_is_adsb() -> None:
    me = 4 << 51 | 1 << 42
    senders = [parse_message(enc.with_crc(0xABC, me, df=18, control=c)) for c in range(8)]
    # Control field 1 means that the address isn't an ICAO address.
    assert [m and m.icao for m in senders] == ["000ABC", "~000ABC", *[None] * 6]


def test_altitude_in_gray_code() -> None:
    """Neighbors differ in one bit: that is the point of the code, and a check of ours."""
    codes = {a: f for f in range(4096) if not f & 0x10 and (a := decode_altitude(f)) is not None}
    altitudes = sorted(codes)
    assert altitudes == list(range(-1200, 126_800, 100))
    for a, b in pairwise(altitudes):
        assert (codes[a] ^ codes[b]).bit_count() == 1
    for altitude in (-1000, 0, 25, 38_000, 50_175):
        m = parse_message(enc.position_message(1, 10, 10, altitude, False))
        assert m is not None
        assert m.altitude_ft == altitude


# -- positions -----------------------------------------------------------------------------------
def test_known_position() -> None:
    assert decode_pair(cpr(EVEN), cpr(ODD), False) == pytest.approx((52.25720, 3.91937), abs=1e-5)
    assert decode_pair(cpr(EVEN), cpr(ODD), True) == pytest.approx((52.26578, 3.93891), abs=1e-5)


def test_zones() -> None:
    assert [longitude_zones(lat) for lat in (0, 10, 10.5, -10.5, 86.9, 87, 87.1, 90)] == [
        59, 59, 58, 58, 2, 2, 1, 1,
    ]  # fmt: skip


@pytest.mark.parametrize("lat", [-89.5, -87.0, -52.3, -10.45, 0.0, 0.001, 35.0, 52.3, 86.6, 89.0])
@pytest.mark.parametrize("lon", [-180.0, -179.9999, -73.2, -0.001, 0.0, 4.7, 179.9999])
def test_positions_everywhere(lat: float, lon: float) -> None:
    even, odd = encode(lat, lon, False), encode(lat, lon, True)
    for newer_odd in (False, True):
        found = decode_pair(even, odd, newer_odd)
        assert found is not None
        assert distance_km(found, (lat, lon)) < 0.02
        assert -180 <= found[1] < 180
    for c in (even, odd):
        # The last position may be on the other side of the 180th meridian.
        near = decode_near(c, (lat - math.copysign(0.3, lat), (lon + 0.5 + 180) % 360 - 180))
        assert near is not None
        assert distance_km(near, (lat, lon)) < 0.02
        assert -180 <= near[1] < 180


def test_pairs_from_different_zones_are_refused() -> None:
    border = 10.4704713  # 59 zones below, 58 above
    assert longitude_zones(border - 0.01) != longitude_zones(border + 0.01)
    assert (
        decode_pair(encode(border - 0.01, 5, False), encode(border + 0.01, 5, True), True) is None
    )


@pytest.mark.parametrize(
    "place", [(51.47, -0.45), (-33.95, 151.18), (40.64, -73.78), (1.36, 103.99)]
)
def test_surface_positions_need_to_be_near(place: tuple[float, float]) -> None:
    even, odd = (encode(*place, o, surface=True) for o in (False, True))
    near = (place[0] + 0.2, place[1] - 0.2)
    found = decode_surface_pair(even, odd, True, near, 80)
    assert found is not None
    assert distance_km(found, place) < 0.01
    assert decode_surface_pair(even, odd, True, (place[0] + 2, place[1]), 80) is None
    assert distance_km(decode_near(even, near) or (0, 0), place) < 0.01


def test_distance_and_bearing() -> None:
    assert distance_km((0, 0), (0, 90)) == pytest.approx(10007.5, abs=1)
    assert distance_km((0, 179.5), (0, -179.5)) == pytest.approx(111.2, abs=0.1)
    for to, bearing in (((1, 0), 0), ((0, 1), 90), ((-1, 0), 180), ((0, -1), 270)):
        assert bearing_deg((0, 0), to) == pytest.approx(bearing)


# -- signals -------------------------------------------------------------------------------------
def signal(
    messages: list[tuple[float, bytes]],
    seconds: float,
    noise_dbfs: float | None = -40,
    amplitude: float = 0.2,
    seed: int = 1,
) -> ComplexArray:
    """IQ with messages at the given times (s)."""
    x = np.zeros(round(seconds * FS), np.complex128)
    for t, message in messages:
        i = round(t * FS)
        x[i : i + 240] += amplitude * np.exp(1j * t * 1e5) * enc.half_bits(message)
    if noise_dbfs is not None:
        rng = np.random.default_rng(seed)
        sigma = math.sqrt(10 ** (noise_dbfs / 10) / 2)
        x += sigma * rng.standard_normal(2 * x.size).view(np.complex128)
    return x.astype(np.complex64)


def decode(iq: ComplexArray, size: int | None = None, **options: float) -> list[Detection]:
    d = AdsbDecoder(FS, **options)
    size = size or max(1, iq.size)
    return [x for i in range(0, iq.size, size) for x in d.process(iq[i : i + size])] + d.flush()


def positions(found: list[Detection]) -> list[tuple[float, float] | None]:
    return [
        None if d.fields["latitude"] is None else (d.fields["latitude"], d.fields["longitude"])
        for d in found
        if "position" in d.fields["type"]
    ]


@cache
def traffic(seconds: float = 3) -> ComplexArray:
    """The simulated radio at 1090 MHz, as an RTL-SDR would deliver it."""
    settings = load_presets()["adsb_1090"].radio
    return simulated_radio(settings, realtime=False).generate(round(seconds * FS))


def test_messages_are_found_in_noise() -> None:
    sent = [(0.001 * (i + 1), bytes.fromhex(m)) for i, m in enumerate(SAMPLES)]
    found = decode(signal(sent, 0.007))
    assert [d.fields["raw"] for d in found] == list(SAMPLES)
    for d, (t, _) in zip(found, sent, strict=True):
        assert d.time_s == pytest.approx(t, abs=1e-6)
        assert d.fields["signal_db"] == pytest.approx(-14, abs=0.5)
        json.dumps(d.to_dict())
    assert positions(found) == [None, (52.26578, 3.93891)]


@pytest.mark.parametrize("first,position", [(EVEN, (52.26578, 3.93891)), (ODD, (52.2572, 3.91937))])
def test_the_newer_message_decides(first: str, position: tuple[float, float]) -> None:
    second = ODD if first == EVEN else EVEN
    iq = signal([(0.001, bytes.fromhex(first)), (0.002, bytes.fromhex(second))], 0.003)
    assert positions(decode(iq)) == [None, position]


def test_corrupted_messages_are_not_repaired() -> None:
    rng = np.random.default_rng(0)
    sent = []
    for i in range(300):
        wrong = int(SAMPLES[i % 5], 16)
        for bit in rng.choice(107, 1 + i % 3, replace=False):  # the format stays right
            wrong ^= 1 << int(bit)
        sent.append((0.0005 * (i + 1), wrong.to_bytes(14, "big")))
    assert decode(signal(sent, 0.16, noise_dbfs=None)) == []


def test_noise_contains_no_aircraft() -> None:
    rng = np.random.default_rng(5)
    d = AdsbDecoder(FS)
    for _ in range(40):  # 10 s
        noise = rng.standard_normal(1_000_000, np.float32).view(np.complex64) * np.float32(0.05)
        assert d.process(noise) == []


@pytest.mark.parametrize("phase", range(8))
def test_messages_between_samples(phase: int) -> None:
    """Aircraft don't transmit in step with our samples, and a receiver filters the pulses."""
    chips = np.repeat(enc.half_bits(bytes.fromhex(CALLSIGN)), 8).astype(float)
    fine = np.concatenate([np.zeros(800 + phase), chips, np.zeros(808 - phase)])
    spectrum = np.fft.rfft(fine)
    spectrum[fine.size // 16 :] = 0  # what fits in 2 MHz
    envelope = np.fft.irfft(spectrum, fine.size)[::8]
    rng = np.random.default_rng(phase)
    noise = 0.01 * rng.standard_normal(2 * envelope.size).view(np.complex128)
    found = decode((0.2 * envelope * np.exp(0.7j) + noise).astype(np.complex64))
    assert [d.fields["callsign"] for d in found] == ["KLM1023"]


@pytest.mark.parametrize("size", [977, 24_576, 65_536, 1_000_003])
def test_block_sizes_do_not_matter(size: int) -> None:
    whole = [d.to_dict() for d in decode(traffic())]
    assert len(whole) > 50
    assert [d.to_dict() for d in decode(traffic(), size)] == whole


def test_messages_across_block_boundaries() -> None:
    iq = signal([(0.0005, bytes.fromhex(CALLSIGN))], 0.001)
    whole = [d.to_dict() for d in decode(iq)]
    assert len(whole) == 1
    for size in (1, 7, 239, 240, 241):
        assert [d.to_dict() for d in decode(iq, size)] == whole
    for cut in range(990, 1250, 3):
        d = AdsbDecoder(FS)
        assert [x.to_dict() for x in d.process(iq[:cut]) + d.process(iq[cut:])] == whole


def test_a_message_may_end_with_the_stream() -> None:
    message = bytes.fromhex(CALLSIGN)
    iq = signal([(0.0001, message)], 0.0001 + 120e-6)
    assert [d.fields["callsign"] for d in decode(iq)] == ["KLM1023"]
    assert decode(iq[:-20]) == []


def test_lost_samples_do_not_join_halves_of_a_message() -> None:
    iq = signal([(0.0005, bytes.fromhex(CALLSIGN)), (0.002, bytes.fromhex(CALLSIGN))], 0.0025)
    for skip in (True, False):
        d = AdsbDecoder(FS)
        found = d.process(iq[:1100])
        if skip:
            d.skip(500)
        found += d.process(iq[1100:]) + d.flush()
        # Contiguous: both. After a loss: only the second, at its place in time.
        assert len(found) == (1 if skip else 2)
        assert found[-1].time_s == pytest.approx(0.002 + (500 / FS if skip else 0), abs=1e-6)


def test_the_command_line_tells_the_decoder_about_losses() -> None:
    d = AdsbDecoder(FS)
    iq = signal([(0.0005, bytes.fromhex(CALLSIGN))], 0.001)
    with DecoderSink(d) as sink:
        sink.write(iq[:1100])
        sink.on_dropped(1100, 500)
        sink.write(iq[1100:])
    assert sink.detections == []


# -- following aircraft --------------------------------------------------------------------------
def replay(messages: list[tuple[float, bytes]], **options: float) -> list[Detection]:
    """Decode messages far apart in time without generating the silence between them."""
    d = AdsbDecoder(FS, **options)
    out: list[Detection] = []
    at = 0
    for t, message in messages:
        start = round(t * FS)
        d.skip(start - 100 - at)
        out += d.process(signal([(100 / FS, message)], 500 / FS, seed=start % 1000))
        at = start + 400
    return out


def pos(lat: float, lon: float, odd: bool, icao: int = 1) -> bytes:
    return enc.position_message(icao, lat, lon, 10_000, odd)


def test_old_pairs_are_not_used() -> None:
    a, b = pos(50, 5, False), pos(50, 5, True)
    assert positions(replay([(1, a), (10.9, b)]))[1] == pytest.approx((50, 5), abs=1e-3)
    assert positions(replay([(1, a), (11.1, b)])) == [None, None]


def test_a_pair_from_different_zones_waits_for_the_next() -> None:
    border = 10.4704713
    sent = [(1, pos(border - 0.001, 5, False)), (1.5, pos(border + 0.001, 5, True))]
    sent.append((2, pos(border + 0.003, 5, False)))
    found = positions(replay(sent))
    assert found[:2] == [None, None]
    assert found[2] == pytest.approx((border + 0.003, 5), abs=1e-3)


def test_after_a_position_one_message_is_enough() -> None:
    sent = [(1, pos(50, 5, False)), (1.5, pos(50, 5, True)), (31, pos(50.05, 5, True))]
    assert positions(replay(sent))[2] == pytest.approx((50.05, 5), abs=1e-3)
    # After a minute it could be anywhere: start again.
    sent[2] = (62, pos(50.05, 5, True))
    assert positions(replay(sent))[2] is None


def test_crossing_the_180th_meridian() -> None:
    sent = [
        (1 + i / 2, pos(-17, (179.99 + 0.002 * i + 180) % 360 - 180, i % 2 == 1)) for i in range(12)
    ]
    found = [p for p in positions(replay(sent)) if p]
    assert len(found) == 11
    assert found[0][1] > 179.9
    assert found[-1][1] < -179.9
    assert all(distance_km(a, b) < 1 for a, b in pairwise(found))


def test_impossible_jumps_are_rejected() -> None:
    sent = [(1, pos(50, 5, False)), (1.5, pos(50, 5, True)), (2, pos(51, 5, False))]
    sent += [(2.5, pos(50.001, 5, True))]
    found = positions(replay(sent))
    assert found[2] is None
    assert found[3] == pytest.approx((50.001, 5), abs=1e-3)
    # If it stays there, the first position must have been the wrong one.
    sent = sent[:2] + [(2 + i / 2, pos(51, 5, i % 2 == 0)) for i in range(6)]
    found = positions(replay(sent))
    assert found[2:5] == [None] * 3
    assert found[-1] == pytest.approx((51, 5), abs=1e-3)


def surface(lat: float, lon: float, odd: bool) -> bytes:
    c = encode(lat, lon, odd, surface=True)
    return enc.with_crc(1, 7 << 51 | odd << 34 | c.lat << 17 | c.lon)


def test_aircraft_on_the_ground_need_a_location() -> None:
    sent = [(1, surface(51.47, -0.45, False)), (1.5, surface(51.47, -0.45, True))]
    assert positions(replay(sent)) == [None, None]
    near = positions(replay(sent, latitude=51.5, longitude=-0.1))
    assert near[1] == pytest.approx((51.47, -0.45), abs=1e-3)
    assert positions(replay(sent, latitude=48.1, longitude=11.6)) == [None, None]


def test_memory_is_bounded() -> None:
    d = AdsbDecoder(FS)
    for i in range(1500):
        d._track(f"{i:06X}", i / 100)
    assert len(d._tracks) == 1000
    assert "0005DB" in d._tracks
    for size in (100, 100_000):
        d.process(np.zeros(size, np.complex64))
    assert d._finder._tail.size < 300


# -- options and the command line ----------------------------------------------------------------
def test_only_two_megasamples() -> None:
    for rate in (1.024e6, 2.4e6):
        with pytest.raises(ValueError, match="exactly 2 MS/s"):
            create_decoder("adsb", rate)
    with pytest.raises(ValueError, match="both latitude and longitude"):
        AdsbDecoder(FS, latitude=5)
    with pytest.raises(ValueError, match="latitude goes"):
        AdsbDecoder(FS, latitude=95, longitude=0)


def test_it_belongs_to_the_preset() -> None:
    assert available_decoders()["adsb"] is AdsbDecoder
    p = load_presets()["adsb_1090"]
    assert p.decoder == "adsb"
    assert AdsbDecoder.default_preset == p.name
    assert (p.radio.center_freq, p.radio.sample_rate, p.radio.gain) == (1090e6, 2e6, 49.6)
    assert not p.radio.bias_tee
    assert "future" not in p.description


def test_decode_command(tmp_path: object) -> None:
    source = simulated_radio(load_presets()["adsb_1090"].radio, realtime=False)
    path = f"{tmp_path}/air"
    with SigMFRecorder.from_source_info(path, source.info()) as rec:
        rec.write(traffic())
    file = f"{path}.sigmf-meta"
    result = CliRunner().invoke(app, ["decode", "adsb", "--file", file, "--json"])
    assert result.exit_code == 0, result.output
    found = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    assert len(found) > 50
    assert {d["fields"]["icao"] for d in found} == {f"F0000{i}" for i in range(1, 7)}
    result = CliRunner().invoke(app, ["decode", "adsb", "--file", file])
    assert "position 5" in result.output
    result = CliRunner().invoke(app, ["decode", "adsb", "--simulate", "-t", "1s"])
    assert result.exit_code == 0
    assert "F00001" in result.output


def test_it_works_without_the_ui_packages() -> None:
    result: subprocess.CompletedProcess[str] = run_without_ui(
        "decode", "adsb", "--simulate", "-t", "1s", "--json"
    )
    assert result.returncode == 0, result.stderr
    assert '"icao": "F0000' in result.stdout


# -- the simulated traffic -----------------------------------------------------------------------
def planes() -> list[SimulatedAircraft]:
    (emitter,) = (e for e in default_scene() if isinstance(e, AdsbTraffic))
    return list(emitter.aircraft)


def test_simulated_aircraft_are_decoded_where_they_are() -> None:
    found = decode(traffic(6))
    by_icao = {f"{p.icao:06X}": p for p in planes()}
    assert 4 <= len(by_icao) <= 6
    seen = set()
    for d in found:
        p, f = by_icao[d.fields["icao"]], d.fields
        if f["latitude"] is not None:
            seen.add(p.callsign)
            assert distance_km((f["latitude"], f["longitude"]), p.position(d.time_s)) < 0.05
            assert f["altitude_ft"] == pytest.approx(p.altitude(d.time_s), abs=13)
        if f["type"] == "velocity":
            assert f["speed_kt"] == pytest.approx(p.speed_kt, abs=1)
            assert abs((f["track_deg"] - p.track_deg(d.time_s) + 180) % 360 - 180) < 1
            assert f["speed_type"] == ("true" if p.sends_airspeed else "ground")
    silent = [p.callsign for p in planes() if not p.sends_position]
    assert len(silent) == 1
    assert seen == {p.callsign for p in planes()} - set(silent)
    assert {d.fields["callsign"] for d in found} - {None} == {p.callsign for p in planes()}


def test_simulated_aircraft_move_as_fast_as_they_say() -> None:
    for p in planes():
        for t in (0.0, 500.0, 5000.0):
            a, b = p.position(t), p.position(t + 1)
            speed = distance_km(a, b) * 3600 / 1.852
            assert speed == pytest.approx(p.speed_kt, rel=0.01)
            assert abs((bearing_deg(a, b) - p.track_deg(t + 0.5) + 180) % 360 - 180) < 1.5
            climb = 60 * (p.altitude(t + 0.5) - p.altitude(t - 0.5))
            assert climb == pytest.approx(p.vertical_rate_fpm(t), abs=1)
            assert abs(climb) < 3000


def test_simulated_signal_does_not_depend_on_blocks() -> None:
    def make(size: int) -> np.ndarray:
        s = SyntheticSource(FS, 1090e6, default_scene(), num_samples=600_000)
        return np.concatenate(list(s.stream(size)))

    whole = make(600_000)
    assert np.abs(whole).max() > 0.15
    for size in (977, 24_576):
        np.testing.assert_array_equal(make(size), whole)


def test_simulation_and_decoder_keep_up() -> None:
    """Far from the limit even on a slow computer: here it takes 0.13 and 0.03 of the time."""
    source = simulated_radio(RadioSettings(center_freq=1090e6, sample_rate=2e6), realtime=False)
    d = AdsbDecoder(FS)
    generating = decoding = 0.0
    for _ in range(163):  # 2 s
        t0 = time.perf_counter()
        block = source.generate(24_576)
        t1 = time.perf_counter()
        d.process(block)
        generating += t1 - t0
        decoding += time.perf_counter() - t1
    assert generating < 1.8
    assert decoding < 1.0


def test_finder_restarts() -> None:
    f = MessageFinder()
    iq = signal([(0.0001, bytes.fromhex(CALLSIGN))], 0.001)
    first = f.process(iq)
    f.reset()
    assert f.process(iq) == first
    assert len(first) == 1
