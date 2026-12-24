"""AIS: messages, their framing and their signal.

The sentences with known contents come from

* the test suite of gpsd, ``test/sample.aivdm`` and the results it expects,
  https://gitlab.com/gpsd/gpsd/-/blob/master/test/sample.aivdm (BSD-2-Clause, The GPSD Project),
* the tests of pyais (MIT, M0r13n),
  https://github.com/M0r13n/pyais/blob/master/tests/test_decode.py
"""

from __future__ import annotations

import json
import time
from functools import cache
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from radiokit.adsb.cpr import bearing_deg, distance_km
from radiokit.ais import CHANNELS, SAMPLE_RATE, Frame, FrameFinder, Message
from radiokit.ais import encoder as enc
from radiokit.ais.framing import checksum, frame_bits, read_frame
from radiokit.ais.message import Eta, ship_type_name, station_kind
from radiokit.ais.sentence import read_sentences, to_sentences
from radiokit.cli.main import app
from radiokit.config.presets import load_presets
from radiokit.decoders import create_decoder
from radiokit.dsp.types import ComplexArray
from radiokit.sinks import SigMFRecorder
from radiokit.sources.synthetic import (
    AisTraffic,
    SimulatedShip,
    SyntheticSource,
    default_scene,
    simulated_radio,
)
from test_ui_optional import run as run_without_ui

FS = int(SAMPLE_RATE)
MMSI = 900_000_001


# --- published sentences ------------------------------------------------------------------------

KNOWN = {
    "class A, turning": (
        ["!AIVDM,1,1,,A,15RTgt0PAso;90TKcjM8h6g208CQ,0*4A"],
        {
            "type": 1, "id": "371798000", "status": 0, "turn": None, "turning": "left",
            "speed_kn": 12.3, "latitude": 48.381633, "longitude": -123.395383, "course": 224.0,
            "heading": 215, "station": "A", "accurate": True, "kind": "ship",
        },
    ),
    "class A, no heading or turn": (
        ["!AIVDM,1,1,,A,16SteH0P00Jt63hHaa6SagvJ087r,0*42"],
        {
            "type": 1, "id": "440348000", "turn": None, "turning": None, "speed_kn": 0.0,
            "latitude": 43.08015, "longitude": -70.7582, "course": 93.4, "heading": None,
        },
    ),
    "message 2": (
        ["!AIVDM,1,1,,B,25Cjtd0Oj;Jp7ilG7=UkKBoB0<06,0*60"],
        {
            "type": 2, "id": "356302000", "turning": "right", "speed_kn": 13.9,
            "latitude": 40.392358, "longitude": -71.626143, "course": 87.7, "heading": 91,
        },
    ),
    "message 3, moored": (
        ["!AIVDM,1,1,,A,38Id705000rRVJhE7cl9n;160000,0*40"],
        {
            "type": 3, "id": "563808000", "status": 5, "turn": 0.0, "turning": None,
            "speed_kn": 0.0, "latitude": 36.91, "longitude": -76.327533, "course": 252.0,
            "heading": 352,
        },
    ),
    "base station": (
        ["!AIVDM,1,1,,A,403OviQuMGCqWrRO9>E6fE700@GO,0*4D"],
        {
            "type": 4, "id": "003669702", "utc": "2007-05-14T19:57:39Z", "kind": "base",
            "latitude": 36.883767, "longitude": -76.352362,
        },
    ),
    "base station without time or position": (
        ["!AIVDM,1,1,,A,402Fha0000Htt<tSF0l4Q@000d20,0*65"],
        {"type": 4, "id": "002470052", "utc": None, "latitude": None, "longitude": None},
    ),
    "ship and voyage": (
        [
            "!AIVDM,2,1,1,A,55?MbV02;H;s<HtKR20EHE:0@T4@Dn2222222216L961O5Gf0NSQEp6ClRp8,0*1C",
            "!AIVDM,2,2,1,A,88888888880,2*25",
        ],
        {
            "type": 5, "id": "351759000", "imo": 9134270, "callsign": "3FOF8",
            "name": "EVER DIADEM", "ship_type": 70, "to_bow": 225, "to_stern": 70, "to_port": 1,
            "to_starboard": 31, "length_m": 295, "beam_m": 32, "draught_m": 12.2,
            "destination": "NEW YORK", "eta": Eta(5, 15, 14, 0),
        },
    ),
    "rescue aircraft": (
        ["!AIVDM,1,1,,B,91b55wi;hbOS@OdQAC062Ch2089h,0*30"],
        {
            "type": 9, "id": "111232511", "altitude_m": 303, "speed_kn": 42.0, "course": 154.5,
            "latitude": 58.144, "longitude": -6.278843, "kind": "sar",
        },
    ),
    "class B": (
        ["!AIVDM,1,1,,A,B52K>;h00Fc>jpUlNV@ikwpUoP06,0*4C"],
        {
            "type": 18, "id": "338087471", "speed_kn": 0.1, "latitude": 40.68454,
            "longitude": -74.072132, "course": 79.6, "heading": None, "station": "B",
        },
    ),
    "class B, extended": (
        ["!AIVDM,1,1,,B,C5N3SRgPEnJGEBT>NhWAwwo862PaLELTBJ:V00000000S0D:R220,0*0B"],
        {
            "type": 19, "id": "367059850", "speed_kn": 8.7, "latitude": 29.543695,
            "longitude": -88.810392, "course": 335.9, "heading": None, "name": "CAPT.J.RIMES",
            "ship_type": 70, "to_bow": 5, "to_stern": 21, "to_port": 4, "to_starboard": 4,
        },
    ),
    "aid to navigation with a long name": (
        [
            "!AIVDM,2,1,5,B,E1mg=5J1T4W0h97aRh6ba84<h2d;W:Te=eLvH50```q,0*46",
            "!AIVDM,2,2,5,B,:D44QDlp0C1DU00,2*36",
        ],
        {
            "type": 21, "id": "123456789", "aid_type": 20, "kind": "aid",
            "name": "CHINA ROSE MURPHY EXPRESS ALERT", "latitude": 47.920618,
            "longitude": -122.698592, "to_bow": 5, "to_stern": 5, "to_port": 5,
            "to_starboard": 5, "virtual": False,
        },
    ),
    "aid to navigation adrift": (
        [
            "!AIVDM,2,1,7,B,E4eHJhPR37q0000000000000000KUOSc=rq4h00000a,0*4A",
            "!AIVDM,2,2,7,B,@20,4*54",
        ],
        {
            "type": 21, "id": "316021442", "aid_type": 1, "name": "DFO2", "latitude": 48.65457,
            "longitude": -123.429155, "off_position": True, "virtual": False,
        },
    ),
    "class B, part A": (
        ["!AIVDM,1,1,,A,H42O55i18tMET00000000000000,2*6D"],
        {"type": 24, "id": "271041815", "name": "PROGUY", "callsign": None},
    ),
    "class B, part B": (
        ["!AIVDM,1,1,,A,H42O55lti4hhhilD3nink000?050,0*40"],
        {
            "type": 24, "id": "271041815", "name": None, "ship_type": 60, "callsign": "TC6163",
            "to_bow": 0, "to_stern": 15, "to_port": 0, "to_starboard": 5,
        },
    ),
}  # fmt: skip


@pytest.mark.parametrize("name", KNOWN)
def test_published_sentences(name: str) -> None:
    sentences, expected = KNOWN[name]
    m = Message.parse(read_sentences(sentences))
    assert m is not None
    got = {key: getattr(m, key) for key in expected}
    for key in ("latitude", "longitude"):
        if expected.get(key) is not None:
            assert got.pop(key) == pytest.approx(expected[key], abs=1e-6)
    assert got == {k: v for k, v in expected.items() if k in got}


@pytest.mark.parametrize("name", ["class A, turning", "base station", "ship and voyage"])
def test_sentences_are_written_like_the_published_ones(name: str) -> None:
    sentences = KNOWN[name][0]
    data = read_sentences(sentences)
    written = to_sentences(data, "A", 1)
    assert "".join(s.split(",")[5] for s in written) == "".join(s.split(",")[5] for s in sentences)
    if len(sentences) == 1:
        assert written == sentences
    assert read_sentences(written) == data
    assert all(len(s) + 2 <= 82 for s in written)


@pytest.mark.parametrize(
    "sentences",
    [
        [],
        ["hello"],
        ["!AIVDM,1,1,,A,15RTgt0PAso;90TKcjM8h6g208CQ,0*4B"],
        ["!AIVDM,1,1,,A,15RTgt0PAso;90TKcjM8h6g208CR,0*4A"],
        KNOWN["ship and voyage"][0][:1],
        KNOWN["ship and voyage"][0][1:],
        [KNOWN["ship and voyage"][0][0], KNOWN["aid to navigation adrift"][0][1]],
    ],
)
def test_damaged_sentences(sentences: list[str]) -> None:
    with pytest.raises(ValueError):
        read_sentences(sentences)


# --- fields -------------------------------------------------------------------------------------


def parse(data: bytes) -> Message:
    m = Message.parse(data)
    assert m is not None
    return m


@pytest.mark.parametrize(
    "data",
    [
        enc.class_a_message(MMSI),
        enc.class_b_message(MMSI),
        enc.extended_class_b_message(MMSI),
        enc.rescue_aircraft_message(MMSI),
        enc.base_message(MMSI),
        enc.aid_message(MMSI),
    ],
)
def test_nothing_available(data: bytes) -> None:
    m = parse(data)
    for key in (
        "latitude", "longitude", "accurate", "speed_kn", "course", "heading", "turn", "turning",
        "status", "altitude_m", "name", "ship_type", "aid_type", "utc", "off_position", "to_bow",
        "length_m", "beam_m",
    ):  # fmt: skip
        assert getattr(m, key) is None, key


def test_nothing_available_in_static_data() -> None:
    m = parse(enc.static_a_message(MMSI))
    for key in (
        "name",
        "callsign",
        "imo",
        "ship_type",
        "draught_m",
        "destination",
        "eta",
        "to_bow",
    ):
        assert getattr(m, key) is None, key
    for data in enc.static_b_messages(MMSI):
        m = parse(data)
        assert (m.name, m.callsign, m.ship_type, m.length_m) == (None,) * 4


def class_a(**raw: int) -> Message:
    """With raw values, also ones that shouldn't be sent."""
    values = {"status": 0, "rate": 0, "speed": 0, "lon": 0, "lat": 0, "course": 0, "heading": 0}
    v = {**values, **raw}
    return parse(
        enc.pack(
            (1, 6), (0, 2), (MMSI, 30), (v["status"], 4), (v["rate"], 8), (v["speed"], 10), (0, 1),
            (v["lon"], 28), (v["lat"], 27), (v["course"], 12), (v["heading"], 9), (0, 31),
        )
    )  # fmt: skip


@pytest.mark.parametrize(
    ("raw", "latitude", "longitude"),
    [
        ({"lat": 90 * 600_000, "lon": 180 * 600_000}, 90, 180),
        ({"lat": -90 * 600_000, "lon": -180 * 600_000}, -90, -180),
        ({"lat": 91 * 600_000}, None, None),
        ({"lon": 181 * 600_000}, None, None),
        ({"lat": 90 * 600_000 + 1}, None, None),
        ({"lon": -180 * 600_000 - 1}, None, None),
        ({"lat": 1 << 26}, None, None),
        ({"lon": 1 << 27}, None, None),
    ],
)
def test_positions(raw: dict[str, int], latitude: float | None, longitude: float | None) -> None:
    m = class_a(**raw)
    assert (m.latitude, m.longitude) == (latitude, longitude)


def test_values_at_the_limits() -> None:
    assert [class_a(speed=n).speed_kn for n in (0, 1022, 1023)] == [0, 102.2, None]
    assert [class_a(course=n).course for n in (0, 3599, 3600, 4095)] == [0, 359.9, None, None]
    assert [class_a(heading=n).heading for n in (0, 359, 360, 511)] == [0, 359, None, None]
    assert [class_a(status=n).status for n in (0, 8, 9, 14, 15)] == [0, 8, None, 14, None]
    turns = {n: class_a(rate=n) for n in (0, 126, -126, 127, -127, -128)}
    assert {n: (m.turn, m.turning) for n, m in turns.items()} == {
        0: (0, None),
        126: (708.7, "right"),
        -126: (-708.7, "left"),
        127: (None, "right"),
        -127: (None, "left"),
        -128: (None, None),
    }


def test_encoder_and_parser_agree() -> None:
    m = parse(enc.class_a_message(MMSI, -12.5, 130.25, speed_kn=12.3, course=359.96, heading=7,
                                  turn=-10, status=7, second=3, kind=3))  # fmt: skip
    assert (m.latitude, m.longitude, m.speed_kn, m.course, m.heading) == (-12.5, 130.25, 12.3, 0, 7)
    assert m.turn == pytest.approx(-10, abs=0.5)
    assert (m.type, m.status, m.turning) == (3, 7, "left")
    m = parse(enc.static_a_message(MMSI, name="A SHIP", callsign="TEST1", ship_type=36, imo=9074729,
                                   size=(10, 2, 3, 4), eta=(12, 0, 24, 60), draught_m=25.5,
                                   destination="NOWHERE"))  # fmt: skip
    assert (m.name, m.callsign, m.destination, m.draught_m) == ("A SHIP", "TEST1", "NOWHERE", 25.5)
    assert (m.length_m, m.beam_m, m.imo, m.eta) == (12, 7, 9074729, None)
    m = parse(enc.aid_message(MMSI, 1, 2, name="A NAME WITH MORE THAN 20 LETTERS", aid_type=30,
                              virtual=True, off_position=False))  # fmt: skip
    assert m.name == "A NAME WITH MORE THAN 20 LETTERS"
    assert (m.virtual, m.off_position, m.kind) == (True, False, "aid")


def test_text() -> None:
    def name(text: str) -> str | None:
        return parse(enc.static_b_messages(MMSI, name=text)[0]).name

    assert name("  SPACES  ") == "SPACES"
    assert name("CUT@OFF") == "CUT"
    assert name("@AWAY") is None
    assert name("                    ") is None
    assert name("<B>&\"'\\/") == "<B>&\"'\\/"  # left to whoever shows it
    every = "".join(chr(c + 64 if c < 32 else c) for c in range(1, 64))
    assert "".join(filter(None, (name("." + every[i : i + 18] + ".") for i in range(0, 63, 18))))
    assert name(every[:20]) == every[:20]


def test_official_numbers_are_not_imo_numbers() -> None:
    assert parse(enc.static_a_message(MMSI, imo=999_999)).imo is None
    assert parse(enc.static_a_message(MMSI, imo=10_000_000)).imo is None


def test_size_of_boats_that_belong_to_a_ship() -> None:
    size = (300, 200, 10, 10)
    assert parse(enc.static_b_messages(981_000_001, size=size)[1]).length_m is None
    assert parse(enc.static_b_messages(MMSI, size=size)[1]).length_m == 500


@pytest.mark.parametrize(
    "data",
    [
        enc.class_a_message(MMSI)[:-1],
        enc.class_a_message(MMSI) + b"\0",
        enc.static_a_message(MMSI)[:-1],
        enc.class_b_message(MMSI) + b"\0\0",
        enc.extended_class_b_message(MMSI)[:-1],
        enc.aid_message(MMSI)[:-1],
        enc.aid_message(MMSI) + bytes(12),
        enc.static_b_messages(MMSI)[1][:-1],
        enc.class_a_message(0),
        enc.class_a_message(1_000_000_000),
        enc.pack((0, 6), (0, 2), (MMSI, 30), (0, 130)),
        b"",
        b"\x04",
    ],
)
def test_wrong_length_or_sender(data: bytes) -> None:
    assert Message.parse(data) is None


def test_other_types_have_only_a_sender() -> None:
    for kind in (6, 8, 12, 27, 28, 63):
        m = parse(enc.pack((kind, 6), (0, 2), (MMSI, 30), (-1, 130)))
        assert {k for k, v in vars(m).items() if v is not None} == {"type", "mmsi", "data"}
        assert m.type == kind


def test_who_sends() -> None:
    kinds = [
        station_kind(n) for n in (2_111_234, 111_111_111, 991_111_111, 970_000_000, 211_000_000)
    ]
    assert kinds == ["base", "sar", "aid", "beacon", "ship"]
    assert parse(enc.class_a_message(1)).id == "000000001"
    assert [ship_type_name(n) for n in (36, 70, 79, 80, 99, 15, 200)] == [
        "sailing vessel", "cargo ship", "cargo ship", "tanker", "other type", "type 15", "type 200",
    ]  # fmt: skip


# --- framing ------------------------------------------------------------------------------------


def after_flag(message: bytes, check: bytes | None = None) -> str:
    return frame_bits(message, check)[24 + 8 :] + "0" * 40


def test_checksum_is_the_usual_one_for_hdlc() -> None:
    # The check value of CRC-16/ISO-HDLC, https://reveng.sourceforge.io/crc-catalogue/16.htm.
    assert checksum(b"123456789") == (0x906E).to_bytes(2, "little")


@pytest.mark.parametrize("fill", [0x00, 0xFF, 0xF8, 0x1F, 0x7E, 0xAA])
def test_bit_stuffing(fill: int) -> None:
    message = bytes([4]) + bytes([fill]) * 20
    bits = after_flag(message)
    assert read_frame(bits) == message
    assert "111111" not in bits[: bits.index("0111111")]


def test_bits_after_five_ones_at_the_end() -> None:
    # Looks for a message whose last bits on the air are 11111, so that the stuffed bit comes last.
    for n in range(1 << 16):
        message = bytes([4]) + bytes(18) + n.to_bytes(2, "big")
        if checksum(message)[1] & 0xFC == 0xF8:
            assert after_flag(message).index("11111001111110") >= 0
            assert read_frame(after_flag(message)) == message
            return
    raise AssertionError("no such message")


def test_every_single_bit_error_is_noticed() -> None:
    message = enc.class_a_message(MMSI, 1, 2)
    bits = after_flag(message)
    end = bits.index("01111110") + 8
    for i in range(end):
        assert read_frame(bits[:i] + "10"[int(bits[i])] + bits[i + 1 :]) is None, i


def test_wrong_checksum_and_impossible_frames() -> None:
    message = enc.class_a_message(MMSI, 1, 2)
    assert read_frame(after_flag(message)) == message
    assert read_frame(after_flag(message, b"\0\0")) is None
    assert read_frame(after_flag(message[:5])) is None  # too short
    assert read_frame(after_flag(bytes([4] * 134))) is None  # too long
    assert read_frame(after_flag(bytes([4] * 133))) == bytes([4] * 133)
    assert read_frame("") is None
    assert read_frame("0" * 300) is None
    assert read_frame("1" * 300) is None
    # Seven 1s are no flag but a transmission breaking off.
    assert read_frame(after_flag(message).replace("0111111", "1111111", 1)) is None


# --- signal -------------------------------------------------------------------------------------

LONG = enc.static_a_message(
    MMSI, name="INVENTED SHIP", callsign="TEST1", destination="NOWHERE", size=(9, 9, 9, 9)
)


def message(n: int) -> bytes:
    return enc.class_a_message(900_000_000 + n, n / 10, -n / 10, speed_kn=n % 100, course=n % 360)


def scene(
    messages: list[tuple[int, str, bytes]],
    *,
    size: int = 0,
    offset: float = 0.0,
    snr_db: float | None = 30.0,
    seed: int = 1,
) -> ComplexArray:
    """Messages at samples, by channel. The SNR is in 25 kHz."""
    bursts = [(at, channel, enc.modulate(data, FS)) for at, channel, data in messages]
    n = size or max(at + x.size for at, _, x in bursts) + 2000
    out = np.zeros(n, complex)
    for i, (at, channel, x) in enumerate(bursts):
        f = CHANNELS[channel] - 162e6 + offset  # type: ignore[index]
        out[at : at + x.size] += x * np.exp(2j * np.pi * f * np.arange(x.size) / FS + 1j * i)
    if snr_db is not None:
        rng = np.random.default_rng(seed)
        power = 10 ** (-snr_db / 10) * FS / 25e3
        noise = rng.standard_normal(n) + 1j * rng.standard_normal(n)
        out += np.sqrt(power / 2) * noise
    return (0.1 * out).astype(np.complex64)


def find(iq: ComplexArray, block: int = 8192) -> list[Frame]:
    finder = FrameFinder(FS)
    out = [f for i in range(0, iq.size, block) for f in finder.process(iq[i : i + block])]
    return out + finder.flush()


def test_one_message() -> None:
    (frame,) = find(scene([(5000, "A", message(1))]))
    assert (frame.data, frame.channel) == (message(1), "A")
    # The training sequence starts after 4 bits in which the power rises.
    assert abs(frame.sample_index - 5000 - 4 * 30) < 15
    assert frame.signal_db == pytest.approx(-20, abs=0.5)
    assert abs(frame.offset_hz) < 60


@pytest.mark.parametrize("snr_db", [None, 30.0])
@pytest.mark.parametrize("start", [0, 1, 7, 14, 23])
def test_any_start(start: int, snr_db: float | None) -> None:
    (frame,) = find(scene([(start, "B", message(2))], snr_db=snr_db))
    assert (frame.data, frame.channel) == (message(2), "B")


def test_blocks_do_not_matter() -> None:
    iq = scene([(3000, "A", message(1)), (9000, "B", LONG), (13_000, "A", message(3))], snr_db=15)
    expected = find(iq, iq.size)
    assert {f.data for f in expected} == {message(1), LONG, message(3)}
    for block in (977, 2880, 4096, 65_536):
        assert find(iq, block) == expected


@pytest.mark.parametrize("offset", [-3000, -1000, 500, 1500, 3000])
def test_frequency_offset(offset: int) -> None:
    sent = [(2000 + 10_000 * i, "AB"[i % 2], message(i + 1)) for i in range(6)]
    frames = find(scene(sent, offset=offset, snr_db=20))
    assert [f.data for f in frames] == [data for _, _, data in sent]
    assert all(abs(f.offset_hz - offset) < 100 for f in frames)


def test_both_channels_at_once() -> None:
    frames = find(scene([(4000, "A", message(1)), (4100, "B", message(2))]))
    assert {(f.channel, f.data) for f in frames} == {("A", message(1)), ("B", message(2))}


def test_messages_that_follow_each_other() -> None:
    # In neighboring time slots, 256 bits or 7680 samples apart.
    sent = [(1000 + 7680 * i, "A", message(i + 1)) for i in range(8)]
    assert [f.data for f in find(scene(sent, snr_db=20))] == [data for _, _, data in sent]


def test_two_and_five_slots() -> None:
    longest = bytes([8 << 2]) + np.random.default_rng(3).bytes(132)
    frames = find(scene([(1000, "A", LONG), (20_000, "B", longest)]))
    assert [f.data for f in frames] == [LONG, longest]


def test_a_message_inside_a_message() -> None:
    # What looks like a training sequence and flag in the data must not start another one.
    data = bytes([8 << 2]) + bytes.fromhex("aaaaaaaa7eaaaaaa7eaaaaaaaa7e55555555557e5555557e55")
    assert [f.data for f in find(scene([(1000, "A", data)]))] == [data]


def test_noise_has_no_messages() -> None:
    rng = np.random.default_rng(5)
    finder = FrameFinder(FS)
    for _ in range(20):
        noise = rng.standard_normal(FS) + 1j * rng.standard_normal(FS)
        assert finder.process((0.1 * noise).astype(np.complex64)) == []
    assert finder.flush() == []
    assert find(np.zeros(FS, np.complex64)) == []


def test_a_strong_carrier_and_the_dc_spike_do_not_hide_messages() -> None:
    iq = scene([(3000, "A", message(1)), (3000, "B", message(2))], snr_db=20)
    assert len(find(iq + np.complex64(1.0))) == 2


def test_lost_samples() -> None:
    first, second = message(1), message(2)
    a, b = scene([(3000, "A", first)], size=20_000), scene([(3000, "A", second)], size=20_000)
    finder = FrameFinder(FS)
    # The first half of one and the second half of the other don't make a message.
    middle = 3000 + 3600
    out = finder.process(a[:middle])
    finder.skip(50_000)
    assert out + finder.process(b[middle:]) + finder.flush() == []
    # What was complete is still reported, and time goes on.
    finder.reset()
    out = finder.process(a[: middle + 5000])
    finder.skip(100_000)
    out += finder.process(b) + finder.flush()
    assert [f.data for f in out] == [first, second]
    assert abs(out[1].sample_index - (middle + 105_000) - 3120) < 15


def test_sensitivity() -> None:
    sent = [(2000 + 8000 * i, "AB"[i % 2], message(i + 1)) for i in range(60)]
    share = {}
    for snr in (8, 12):
        found = {f.data for f in find(scene(sent, snr_db=snr, offset=700))}
        assert found <= {data for _, _, data in sent}
        share[snr] = len(found) / len(sent)
    assert share[8] > 0.4
    assert share[12] > 0.9


def test_other_rates_and_centers() -> None:
    with pytest.raises(ValueError, match="aren't both within"):
        FrameFinder(FS, 161.85e6)
    with pytest.raises(ValueError, match="needs"):
        create_decoder("ais", 48_000)
    from radiokit.dsp.resample import resample

    iq = scene([(9000, "A", message(1)), (9000, "B", message(2))])
    x = resample(iq, FS, 1_024_000)
    t = np.arange(x.size) / 1_024_000
    x = (x * np.exp(2j * np.pi * 250e3 * t)).astype(np.complex64)
    decoder = create_decoder("ais", 1_024_000, center_freq=161.75e6)
    assert len(decoder.process(x) + decoder.flush()) == 2


# --- decoder and command ------------------------------------------------------------------------


def test_decoder() -> None:
    decoder = create_decoder("ais", FS)
    iq = scene([(3000, "A", message(7)), (12_000, "B", LONG)])
    found = decoder.process(iq) + decoder.flush()
    assert [d.fields["mmsi"] for d in found] == ["900000007", "900000001"]
    assert found[0].fields["latitude"] == 0.7
    assert found[0].time_s == pytest.approx(3120 / FS, abs=1e-4)
    assert "INVENTED SHIP" in found[1].summary
    assert read_sentences(found[1].fields["nmea"]) == LONG
    # Messages from before a gap aren't lost.
    decoder.reset()
    assert decoder.process(iq[:12_000]) == []
    decoder.skip(1000)
    assert len(decoder.process(iq[:10])) == 1


def test_it_works_without_the_ui_packages() -> None:
    result = run_without_ui("decode", "ais", "--simulate", "-t", "2s", "--json")
    assert result.returncode == 0, result.stderr
    assert '"mmsi": "900000001"' in result.stdout


def test_nmea_is_only_for_ais() -> None:
    result = CliRunner().invoke(app, ["decode", "adsb", "--simulate", "--nmea"])
    assert result.exit_code != 0
    assert "--nmea" in result.output
    result = CliRunner().invoke(app, ["decode", "ais", "--simulate", "--nmea", "--json"])
    assert result.exit_code != 0


# --- the simulated traffic ----------------------------------------------------------------------


def channels() -> list[AisTraffic]:
    return [e for e in default_scene() if isinstance(e, AisTraffic)]


@cache
def traffic(seconds: float = 13) -> ComplexArray:
    source = simulated_radio(load_presets()["ais"].radio, realtime=False)
    return source.generate(round(seconds * FS))


def test_simulated_messages_never_overlap_on_a_channel() -> None:
    assert [e.freq for e in channels()] == list(CHANNELS.values())
    for emitter in channels():
        times = sorted(
            (t, t + enc.modulate(m, FS).size / FS) for t, m, _ in emitter.messages(0, 800)
        )
        assert len(times) > 200
        assert all(end < start for (_, end), (start, _) in pairwise(times))


def test_every_simulated_message_is_decoded() -> None:
    sent = {(m, "AB"[e.channel]) for e in channels() for t, m, _ in e.messages(0, 12.8)}
    frames = find(traffic())
    assert {(f.data, f.channel) for f in frames} == sent
    messages = [parse(f.data) for f in frames]
    assert {m.type for m in messages} == {1, 4, 5, 9, 18, 21, 24}
    # None of the numbers could be a real one: no ship's begins with 9, and 900 is no country.
    for m in messages:
        assert m.id.startswith(("9000000", "0090000", "1119000", "9990000"))
    # Two at the same time, one on each channel.
    starts = sorted(f.sample_index for f in frames)
    assert min(b - a for a, b in pairwise(starts)) < 30


def test_simulated_ships_move_as_fast_as_they_say() -> None:
    ship = SimulatedShip(51.45, 2.55, radius_km=9, speed_kn=16, start_deg=200)
    for t in (0.0, 1000.0, 9000.0):
        a, b = ship.position(t), ship.position(t + 10)
        assert distance_km(a, b) * 360 / 1.852 == pytest.approx(16, rel=0.01)
        assert abs((bearing_deg(a, b) - ship.course(t + 5) + 180) % 360 - 180) < 1.5
    assert SimulatedShip(1, 2).position(0) == SimulatedShip(1, 2).position(999)


def test_simulated_signal_does_not_depend_on_blocks() -> None:
    def make(size: int) -> np.ndarray:
        s = SyntheticSource(FS, 162e6, default_scene(), num_samples=600_000)
        return np.concatenate(list(s.stream(size)))

    whole = make(600_000)
    assert np.abs(whole).max() > 0.05
    for size in (977, 8192):
        np.testing.assert_array_equal(make(size), whole)


def test_simulation_and_decoder_keep_up() -> None:
    """Far from the limit even on a slow computer: here it takes 0.1 of the time for each."""
    source = simulated_radio(load_presets()["ais"].radio, realtime=False)
    finder = FrameFinder(FS)
    generating = decoding = 0.0
    for _ in range(176):  # 5 s
        t0 = time.perf_counter()
        block = source.generate(8192)
        t1 = time.perf_counter()
        finder.process(block)
        generating += t1 - t0
        decoding += time.perf_counter() - t1
    assert generating < 3.5
    assert decoding < 2.5


def test_decode_command(tmp_path: Path) -> None:
    source = simulated_radio(load_presets()["ais"].radio, realtime=False)
    path = f"{tmp_path}/sea"
    with SigMFRecorder.from_source_info(path, source.info()) as rec:
        rec.write(traffic())

    def run(*options: str) -> str:
        result = CliRunner().invoke(app, ["decode", "ais", *options])
        assert result.exit_code == 0, result.output
        return result.stdout

    file = ("--file", f"{path}.sigmf-meta")
    found = [json.loads(line) for line in run(*file, "--json").splitlines()]
    assert {d["fields"]["name"] for d in found} >= {"TEST FERRY", "DEMO TANKER", None}
    assert found[0]["decoder"] == "ais"
    text = run(*file)
    assert "TEST FERRY" in text and "position not available" in text
    # Nothing but sentences, and the same messages.
    lines = run(*file, "--nmea").splitlines()
    assert lines == [s for d in found for s in d["fields"]["nmea"]]
    single = [s for s in lines if s.startswith("!AIVDM,1,1,")]
    assert Message.parse(read_sentences(single[:1]))
    assert "900000005" in run("--simulate", "-t", "2s")


def test_a_recording_with_another_center(tmp_path: Path) -> None:
    """The decoder is told where the recording was made."""
    settings = load_presets()["ais"].radio.model_copy(
        update={"center_freq": 161.8e6, "sample_rate": 1.024e6}
    )
    source = simulated_radio(settings, realtime=False)
    with SigMFRecorder.from_source_info(f"{tmp_path}/x", source.info()) as rec:
        rec.write(source.generate(round(1.7 * 1.024e6)))
    result = CliRunner().invoke(app, ["decode", "ais", "--file", f"{tmp_path}/x.sigmf-meta"])
    assert "009000001" in result.output and "900000001" in result.output
