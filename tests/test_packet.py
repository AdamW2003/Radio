"""Packet radio: frames, addresses, APRS and the signal.

Packets with known contents are the examples of the APRS Protocol Reference, versions 1.0.1 and 1.2
draft C (https://github.com/wb2osz/aprsspec).
"""

from __future__ import annotations

import json
import time
import wave
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from typer.testing import CliRunner

from radiokit import hdlc
from radiokit.cli.main import app
from radiokit.config.presets import load_presets
from radiokit.decoders import create_decoder, get_decoder
from radiokit.dsp.types import ComplexArray
from radiokit.packet import Address, Frame, FrameFinder, Packet, Report
from radiokit.packet import encoder as enc
from radiokit.packet.ax25 import MAX_BYTES, clean
from radiokit.sinks import SigMFRecorder
from radiokit.sources.synthetic import PacketTraffic, SyntheticSource, default_scene
from test_ui_optional import run as run_without_ui

FS = 96_000
HELLO = enc.frame("TEST1", "CQ", "SIMSAT*", "=" + enc.position(51.4779, 0.0) + "Hello")


def parse(info: bytes | str, destination: str = "APRS") -> Report:
    packet = Packet.parse(enc.frame("TEST1", destination, "", info))
    assert packet is not None
    return Report.parse(packet)


# --- frames -------------------------------------------------------------------------------------
def test_checksum_is_the_published_one() -> None:
    # "CRC-16/X-25" of "123456789" is 0x906E, https://reveng.sourceforge.io/crc-catalogue/16.htm.
    # The low byte is sent first.
    assert hdlc.checksum(b"123456789") == b"\x6e\x90"


@pytest.mark.parametrize("fill", [0x00, 0xFF, 0x7E, 0x3F])
def test_the_longest_frame(fill: int) -> None:
    data = bytes([fill]) * MAX_BYTES
    bits = hdlc.frame_bits(data)
    assert len(bits) <= hdlc.longest_frame(8 * MAX_BYTES) + 16
    assert hdlc.read_frame(bits[8:], 8, 8 * MAX_BYTES) == data
    assert hdlc.read_frame(bits[8:], 8, 8 * MAX_BYTES - 8) is None


def test_addresses() -> None:
    packet = Packet.parse(enc.frame("DEMO2-9", "CQ", "SIMSAT*,WIDE2-1", "Hi"))
    assert packet is not None
    assert packet.source == Address("DEMO2", 9)
    assert packet.path == (Address("SIMSAT", 0, True), Address("WIDE2", 1))
    assert packet.repeaters == ("SIMSAT",)
    assert str(packet) == "DEMO2-9>CQ,SIMSAT*,WIDE2-1:Hi"
    # Only the last station that sent it on is marked, as is usual.
    both = Packet.parse(enc.frame("A", "B", "C*,D-15*,E", "x"))
    assert both is not None
    assert both.route == "C,D-15*,E"
    assert both.repeaters == ("C", "D-15")


@pytest.mark.parametrize(
    "data",
    [
        b"",
        HELLO[:14],  # no contents
        HELLO[:22],  # no protocol
        bytes(len(HELLO)),  # addresses never end
        b"\xff" * 40,
        b"\x01" + HELLO[1:],  # they end inside a callsign
        enc.frame("low", "CQ", "", "x"),
        enc.frame("A B", "CQ", "", "x"),
        enc.frame("", "CQ", "", "x"),
        enc.frame("A", "B", ",".join("ABCDEFGHI"), "x"),  # nine repeaters
        enc.frame("A", "B", "", "x" * 400),
    ],
)
def test_what_is_not_a_packet(data: bytes) -> None:
    assert Packet.parse(data) is None


def test_random_bytes_do_no_harm() -> None:
    rng = np.random.default_rng(3)
    for i in range(3000):
        info = rng.integers(0, 256, rng.integers(0, 60), np.uint8).tobytes()
        for kind in b"!=/@;):>`'":
            report = parse(bytes([kind]) + info, "S32U6T" if i % 2 else "APRS")
            assert report.text.isprintable()
            if report.latitude is not None and report.longitude is not None:
                assert abs(report.latitude) <= 90
                assert abs(report.longitude) <= 180
        Packet.parse(info)


@pytest.mark.parametrize(
    ("control", "kind"), [(0x3F, "SABM"), (0x73, "UA"), (0x11, "RR"), (0x00, "I"), (0x03, "UI")]
)
def test_kinds_of_frames(control: int, kind: str) -> None:
    packet = Packet.parse(enc.frame("A", "B", "", "=" + enc.position(1, 2), control))
    assert packet is not None
    assert packet.kind == kind
    # Only the unconnected ones are APRS.
    assert Report.parse(packet).kind == ("position" if kind == "UI" else "other")


def test_text_is_made_safe() -> None:
    nasty = "<b>\x00\x1b[31m\u202eabc\r\nd\xff".encode() + b"\xff\xfe"
    text = clean(nasty)
    assert text == "<b>\ufffd\ufffd[31m\ufffdabc dÿ\ufffd\ufffd"
    assert text.isprintable()
    assert len(clean("x" * 1000)) == 256
    assert len(parse(">" + "y" * 250).text) == 200


# --- APRS ---------------------------------------------------------------------------------------
CAR = {"latitude": 49.05833, "longitude": -72.02917, "symbol": "car"}
PACKED = {"latitude": 49.5, "longitude": -72.75}

KNOWN: dict[str, tuple[str, dict[str, Any]]] = {
    "plain": (
        "!4903.50N/07201.75W-Test 001234",
        {**CAR, "symbol": "house", "text": "Test 001234", "within_km": None, "course": None},
    ),
    "with altitude": (
        "!4903.50N/07201.75W-Test /A=001234",
        {"altitude_m": 376, "text": "Test"},
    ),
    "with time": ("/092345z4903.50N/07201.75W>Test1234", {**CAR, "text": "Test1234"}),
    "with local time": ("@092345/4903.50N/07201.75W>Test1234", CAR),
    "moving": (
        "@092345/4903.50N/07201.75W>088/036",
        {**CAR, "course": 88, "speed_kn": 36, "text": ""},
    ),
    "to the nearest minute": (
        "!4903.  N/07201.75W-",
        {"latitude": 49.05, "longitude": -72.01667, "within_km": 1.9},
    ),
    "to the nearest degree": (
        "!49  .  N/072  .  W-",
        {"latitude": 49.0, "longitude": -72.0, "within_km": 111.1},
    ),
    "unknown position": ("!0000.00N\\00000.00W.", {"kind": "other", "latitude": None}),
    "compressed": ("=/5L!!<*e7> sTComment", {**PACKED, "course": None, "text": "Comment"}),
    "compressed, moving": ("=/5L!!<*e7>7P[", {**PACKED, "course": 88, "speed_kn": 36.2}),
    "compressed, with range": ("=/5L!!<*e7>{?!", {**PACKED, "course": None, "speed_kn": None}),
    "compressed, with altitude": ("=/5L!!<*e7OS]S", {**PACKED, "altitude_m": 3049}),
    "compressed, with time": ("@092345z/5L!!<*e7>{?!", PACKED),
    "object": (
        ";LEADER   *092345z4903.50N/07201.75W>088/036",
        {**CAR, "kind": "object", "name": "LEADER", "gone": False, "course": 88},
    ),
    "object that is gone": (
        ";LEADER   _092345z4903.50N/07201.75W>088/036",
        {"kind": "object", "name": "LEADER", "gone": True},
    ),
    "compressed object": (
        ";LEADER   *092345z/5L!!<*e7>7P[",
        {**PACKED, "name": "LEADER", "speed_kn": 36.2},
    ),
    "item": (
        ")AID #2!4903.50N/07201.75WA",
        {"kind": "object", "name": "AID #2", "latitude": 49.05833, "gone": False},
    ),
    "compressed item": (")MOBIL!\\5L!!<*e79 sT", {**PACKED, "name": "MOBIL"}),
    "message": (":WU2Z     :Testing{003", {"kind": "message", "to": "WU2Z", "text": "Testing"}),
    "status": (">092345zNet Control Center", {"kind": "status", "text": "Net Control Center"}),
    "wind of a weather station": (
        "!4903.50N/07201.75W_220/004g005t077",
        {"symbol": "weather station", "course": None, "speed_kn": None},
    ),
}


@pytest.mark.parametrize("name", KNOWN)
def test_published_examples(name: str) -> None:
    info, expected = KNOWN[name]
    report = parse(info)
    assert {key: getattr(report, key) for key in expected} == expected


def test_published_mic_e_example() -> None:
    # Latitude 33°25.64' N from the destination, longitude 112°7.74' W, 20 knots, 251°, a jeep.
    # (The example leaves out that S32UVT stands for an offset of 100 degrees, and S32U6T for 0.)
    report = parse(b'`(_fn"Oj/', "S32UVT")
    assert (report.latitude, report.longitude) == (33.42733, -112.129)
    assert (report.speed_kn, report.course, report.symbol) == (20, 251, "jeep")
    assert parse(b'`(_fn"Oj/', "S32U6T").longitude == -12.129
    vague = parse(b'`(_fn"Oj/', "T4SQZZ")
    assert (vague.latitude, vague.longitude, vague.within_km) == (44.51667, -112.11667, 1.9)
    # 61 m, https://github.com/wb2osz/aprsspec, "Altitude in Mic-E Status Text"
    high = parse(b'`(_fn"Oj/]"4T}Hello=', "S32UVT")
    assert (high.altitude_m, high.text) == (61, "Hello")


@pytest.mark.parametrize("latitude", [0.5, 51.4779, -33.8568, 89.99, -89.99])
@pytest.mark.parametrize("longitude", [0.01, 5.5, 9.99, 10, 99.99, 100, 109.99, 110, 151.2, 179.99])
@pytest.mark.parametrize("sign", [1, -1])
def test_positions_everywhere(latitude: float, longitude: float, sign: int) -> None:
    longitude *= sign
    destination, contents = enc.mic_e(latitude, longitude, course=359, speed_kn=123)
    fast = parse(contents, destination)
    assert (fast.course, fast.speed_kn) == (359, 123)
    for report in (fast, parse("!" + enc.position(latitude, longitude))):
        assert report.latitude == pytest.approx(latitude, abs=0.0001)
        assert report.longitude == pytest.approx(longitude, abs=0.0001)


@pytest.mark.parametrize(
    "info",
    [
        "", "!", "=4903.50N", "!9903.50N/07201.75W-", "!4963.50N/07201.75W-",
        "!4903.50N/18101.75W-", "/4903.50N/07201.75W-", ";LEADER   *4903.50N/07201.75W>",
        ")A!4903.50N/07201.75WA", ";         *092345z4903.50N/07201.75W>", ":SHORT:x",
    ],
)  # fmt: skip
def test_what_cannot_be_understood_is_only_text(info: str) -> None:
    report = parse(info)
    assert report.kind == "other"
    assert report.latitude is None


# --- signal -------------------------------------------------------------------------------------
@cache
def sent(data: bytes = HELLO, **options: Any) -> ComplexArray:
    return enc.modulate(data, FS, **options)


def on_air(*parts: ComplexArray, noise_db: float = -60, seed: int = 0) -> ComplexArray:
    """Transmissions with a pause before, between and after them, and noise in 12 kHz."""
    pause = np.zeros(FS // 5, np.complex64)
    x = np.concatenate([pause, *(y for part in parts for y in (part, pause))])
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal((x.size, 2)) @ [1, 1j] * np.sqrt(0.5 * FS / 12e3)
    return (x + 10 ** (noise_db / 20) * noise).astype(np.complex64)


def find(x: ComplexArray, search_hz: float = 0, rate: float = FS, **kw: float) -> list[Frame]:
    finder = FrameFinder(rate, search_hz=search_hz, **kw)
    return finder.process(x) + finder.flush()


def shifted(x: ComplexArray, hz: float) -> ComplexArray:
    return (x * np.exp(2j * np.pi * hz / FS * np.arange(x.size))).astype(np.complex64)


def test_one_packet() -> None:
    (frame,) = find(on_air(0.1 * sent()))
    assert frame.data == HELLO
    assert frame.signal_db == pytest.approx(-20, abs=1)
    assert frame.offset_hz == pytest.approx(0, abs=50)
    at = FS / 5 + 45 * 8 * FS / 1200  # 45 other flags come first
    assert frame.sample_index == pytest.approx(at, abs=FS / 1200)


def test_blocks_do_not_matter() -> None:
    x = on_air(sent(), sent(enc.frame("DEMO2", "CQ", "", "x")), noise_db=-14)
    whole = find(x, 5e3)
    assert len(whole) == 2
    finder, rng = FrameFinder(FS, search_hz=5e3), np.random.default_rng(1)
    found, i = [], 0
    while i < x.size:
        n = int(rng.integers(1, 20_000))
        found += finder.process(x[i : i + n])
        i += n
    assert found + finder.flush() == whole
    finder.reset()
    assert finder.process(x) + finder.flush() == whole


@pytest.mark.parametrize("offset", [-10_900, -4_000, 0, 1_400, 7_500, 10_900])
def test_doppler_shift_is_searched(offset: int) -> None:
    (frame,) = find(shifted(on_air(sent(), noise_db=-14), offset), 11e3)
    assert frame.data == HELLO
    assert frame.offset_hz == pytest.approx(offset, abs=300)


def test_doppler_shift_that_changes_fast() -> None:
    """Overhead at 437 MHz it changes by about 200 Hz per second."""
    x = on_air(*[sent()] * 6)
    t = np.arange(x.size) / FS
    moving = x * np.exp(2j * np.pi * (3000 * t - 200 * t**2 / 2))
    assert len(find(moving.astype(np.complex64), 11e3)) == 6


@pytest.mark.parametrize("twist_db", [-8, 8])
def test_one_tone_is_weaker(twist_db: float) -> None:
    assert len(find(on_air(sent(twist_db=twist_db), noise_db=-20))) == 1


@pytest.mark.parametrize("bit_rate", [1194, 1206])
def test_a_clock_that_is_off(bit_rate: float) -> None:
    long = enc.frame("TEST1", "CQ", "", "U" * 250)
    assert len(find(on_air(sent(long, bit_rate=bit_rate), noise_db=-20))) == 1


def test_packets_that_follow_each_other_with_one_flag_between() -> None:
    frames = [enc.frame("TEST1", "CQ", "", f"number {i}") for i in range(3)]
    bits = hdlc.FLAG * 20 + "".join(hdlc.frame_bits(f)[:-8] for f in frames) + hdlc.FLAG
    levels = hdlc.nrzi(bits).repeat(FS // 1200)
    sound = np.sin(2 * np.pi * np.cumsum(np.where(levels > 0, 2200, 1200)) / FS)
    x = np.exp(2j * np.pi * 3000 * np.cumsum(sound) / FS)
    assert [f.data for f in find(on_air(x.astype(np.complex64)))] == frames


def test_the_same_packet_twice_is_reported_twice_and_not_more() -> None:
    assert len(find(on_air(sent(), sent()), 11e3)) == 2


def test_wrong_checksum_is_not_reported() -> None:
    assert find(on_air(sent(check=b"\0\0"))) == []


def test_noise_has_no_packets() -> None:
    assert find(on_air(np.zeros(20 * FS, np.complex64), noise_db=0), 11e3) == []


def test_sensitivity() -> None:
    """Signal to noise ratio in 12 kHz. Below about 9 dB, FM itself stops working."""
    x = on_air(*[sent()] * 20, noise_db=-12)
    assert len(find(x)) >= 19
    assert len(find(shifted(x, 9_700), 11e3)) >= 19


def test_lost_samples() -> None:
    x = on_air(sent(), sent())
    half = x.size // 2
    finder = FrameFinder(FS)
    first = finder.process(x[: half - 2000])
    finder.skip(4000)
    rest = finder.process(x[half + 2000 :]) + finder.flush()
    whole = find(x)
    assert [f.data for f in first + rest] == [HELLO] * 2
    for a, b in zip(first + rest, whole, strict=True):
        assert a.sample_index == pytest.approx(b.sample_index, abs=5)


def test_audio() -> None:
    for rate in (8000, 11_025, 22_050, 48_000):
        sound = enc.audio(HELLO, rate)
        finder = FrameFinder.for_audio(rate)
        silence = np.zeros(rate // 4)
        x = np.concatenate([silence, 0.02 * sound, silence]).astype(np.float32)
        (frame,) = finder.process(x) + finder.flush()
        assert frame.data == HELLO
        assert (frame.signal_db, frame.offset_hz) == (None, None)


def test_what_cannot_work_is_refused() -> None:
    with pytest.raises(ValueError, match="aren't within"):
        FrameFinder(24e3, search_hz=11e3)
    with pytest.raises(ValueError, match="farther than"):
        FrameFinder(1e6, search_hz=20e3)
    with pytest.raises(ValueError, match="at least 8000"):
        get_decoder("packet").for_audio(4000)
    with pytest.raises(ValueError, match="needs"):
        create_decoder("packet", 10e3)


# --- decoder and simulation ---------------------------------------------------------------------
def test_decoder() -> None:
    x = on_air(sent())
    decoder = create_decoder("packet", FS)
    (found,) = decoder.process(x) + decoder.flush()
    assert found.summary.startswith("TEST1>CQ,SIMSAT*:=5128.67N/00000.00E-Hello")
    assert found.fields["repeaters"] == ["SIMSAT"]
    assert found.fields["latitude"] == pytest.approx(51.4779, abs=1e-4)
    assert found.time_s == pytest.approx(0.49, abs=0.02)
    json.dumps(found.to_dict())
    decoder.reset()
    assert decoder.process(x) + decoder.flush() == [found]


def test_it_works_without_the_ui_packages() -> None:
    result = run_without_ui("decode", "packet", "--simulate", "-t", "1.5s")
    assert result.returncode == 0, result.stderr
    assert "TEST1>CQ,SIMSAT*" in result.stdout


def test_simulated_packets() -> None:
    emitters = [e for e in default_scene() if isinstance(e, PacketTraffic)]
    assert sorted(e.freq for e in emitters) == [145.825e6, 437.825e6]
    traffic = PacketTraffic(437.825e6, emitters[0].frames, every_s=1.5, offset_hz=6e3)
    source = SyntheticSource(256e3, 437.9e6, [traffic], noise_dbfs=-50, emulate_rtlsdr=True)
    n = len(traffic.frames)
    x = source.capture(round((n * 1.5) * 256e3))
    finder = FrameFinder(256e3, offset_hz=-75e3, search_hz=11e3)
    started = time.monotonic()
    found = finder.process(x) + finder.flush()
    assert time.monotonic() - started < n * 1.5  # keeps up
    assert [f.data for f in found] == list(traffic.frames)
    # Never mistaken for real stations: none of these begins like a callsign of any country.
    for data in traffic.frames:
        packet = Packet.parse(data)
        assert packet is not None
        assert packet.source.callsign in ("TEST1", "DEMO2", "MOCK3", "FAKE4", "NOPOS5", "SIMSAT")


def test_simulated_signal_does_not_depend_on_blocks() -> None:
    def make() -> SyntheticSource:
        traffic = PacketTraffic(145.825e6, [HELLO], every_s=0.9)
        return SyntheticSource(96e3, 145.82e6, [traffic], noise_dbfs=None)

    whole, parts = make().capture(96_000), make()
    assert np.allclose(np.concatenate([parts.capture(n) for n in (1, 40_000, 55_999)]), whole)


def test_preset() -> None:
    preset = load_presets()["iss_packet"]
    assert preset.decoder == "packet"
    assert preset.radio.center_freq == 437.825e6


def test_decode_command(tmp_path: Path) -> None:
    runner = CliRunner()
    with SigMFRecorder(tmp_path / "pass", FS, 437.825e6) as rec:
        rec.write(shifted(on_air(sent()), 8e3))
    args = ["decode", "packet", "--file", str(tmp_path / "pass.sigmf-meta"), "--json"]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    fields = json.loads(result.output)["fields"]
    assert (fields["source"], fields["text"]) == ("TEST1", "Hello")
    assert fields["offset_hz"] == pytest.approx(8e3, abs=300)

    sound = np.concatenate([np.zeros(4000), 0.5 * enc.audio(HELLO, 22_050), np.zeros(4000)])
    with wave.open(str(tmp_path / "pass.wav"), "wb") as wav:
        wav.setparams((1, 2, 22_050, 0, "NONE", ""))
        wav.writeframes((sound * 32767).astype("<i2").tobytes())
    result = runner.invoke(app, ["decode", "packet", "--file", str(tmp_path / "pass.wav")])
    assert result.exit_code == 0, result.output
    assert "TEST1>CQ,SIMSAT*:" in result.output
