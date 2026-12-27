"""RDS: blocks, groups, what a station says about itself, and the signal.

Encoder and decoder could agree with each other and both be wrong. So the numbers here are from
elsewhere:

* Checkwords, offset words and syndromes from annexes B and C of the standard (EN 50067:1998, as
  contained in NRSC-4 of 1998), the example of a date from its annex G.
* Groups that real stations sent, as noted down by listeners. They are quoted, with place and date,
  in the tests of redsea (https://github.com/windytan/redsea).
"""

from __future__ import annotations

import datetime as dt
import json
import time
import wave
from collections.abc import Callable, Iterable
from functools import cache
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from typer.testing import CliRunner

from radiokit.cli.main import app
from radiokit.decoders import create_decoder
from radiokit.dsp.types import ComplexArray
from radiokit.rds import CHANNEL_HZ, BitReceiver, Block, Group, GroupFinder, RdsReceiver, Station
from radiokit.rds import encoder as enc
from radiokit.rds.demod import BIT_RATE
from radiokit.rds.encoder import Data
from radiokit.rds.framing import OFFSETS, checkword
from radiokit.rds.text import decode, encode, programme_type, region_for
from radiokit.server.config import SAMPLE_RATES
from radiokit.sinks import SigMFRecorder
from radiokit.sources.synthetic import FmStation, FmTone, SyntheticSource, default_scene
from test_ui_optional import run as run_without_ui

FS = 250e3
PI = 0x0F01
NAME, TEXT = "SIM ONE", "This station is simulated"
PROGRAMME = enc.programme(enc.name_groups(PI, NAME), enc.text_groups(PI, TEXT))


# --- blocks and groups --------------------------------------------------------------------------
def test_checkwords_are_the_published_ones() -> None:
    # Annex B, the example of a code vector, without and with offset word B.
    assert f"{checkword(1):010b}" == "0110111001"
    assert f"{checkword(1) ^ OFFSETS['B']:010b}" == "0000100001"
    assert f"{checkword(0xFFFF):010b}" == "0011001101"
    assert f"{checkword(0xFFFF) ^ OFFSETS['B']:010b}" == "0101010101"
    # Table A.1
    assert {name: f"{word:010b}" for name, word in OFFSETS.items()} == {
        "A": "0011111100",
        "B": "0110011000",
        "C": "0101101000",
        "C'": "1101010000",
        "D": "0110110100",
    }


def find(bits: str) -> tuple[list[Group], GroupFinder]:
    finder = GroupFinder()
    return list(finder.process((int(b), float(i)) for i, b in enumerate(bits))), finder


def stream(groups: Iterable[Data]) -> str:
    return "".join(enc.group_bits(g) for g in groups)


def flip(bits: str, *places: int) -> str:
    out = list(bits)
    for i in places:
        out[i] = "10"[int(out[i])]
    return "".join(out)


def data(group: Group) -> list[int | None]:
    return [None if b is None else b.data for b in group.blocks]


def test_groups_are_found_from_any_bit() -> None:
    for start in range(0, 104, 7):
        found, finder = find(stream(PROGRAMME)[start:])
        assert [data(g) for g in found[-10:]] == [list(g) for g in PROGRAMME[-10:]]
        assert finder.synchronized and finder.repaired == finder.rejected == 0
        assert [g.at for g in found[-2:]] == [
            len(PROGRAMME) * 104 - start - 1 - 104,
            len(PROGRAMME) * 104 - start - 1,
        ]


def test_only_short_errors_are_repaired() -> None:
    bits = stream(PROGRAMME)
    at = 6 * 104 + 30  # in block 2 of group 6. (The first is needed to find the beginning.)
    for wrong in ([at], [at, at + 1]):
        found, finder = find(flip(bits, *wrong))
        assert (finder.repaired, finder.rejected) == (1, 0)
        assert data(found[5]) == list(PROGRAMME[6])
        assert [b is not None and b.repaired for b in found[5].blocks] == [
            False,
            True,
            False,
            False,
        ]
    for wrong in ([at, at + 2], [at, at + 1, at + 2]):
        found, finder = find(flip(bits, *wrong))
        assert (finder.repaired, finder.rejected) == (0, 1)
        assert data(found[5]) == [PI, None, *PROGRAMME[6][2:]]
    # These two look like another single one, which would make it a group of version B. The offset
    # word of block 3 says that it isn't.
    found, _ = find(flip(bits, at, at + 9))
    assert data(found[5]) == [PI, None, *PROGRAMME[6][2:]]


def test_quality_is_the_part_of_good_blocks() -> None:
    bits = stream(PROGRAMME * 6)
    _, finder = find(bits)
    assert finder.quality == 1
    # One wrong bit in every fourth block. They are repaired, but reception isn't perfect.
    _, finder = find(flip(bits, *range(10, len(bits), 104)))
    assert finder.quality == pytest.approx(0.75, abs=0.02)
    assert finder.received > 200


def test_after_missing_bits_the_beginning_is_found_again() -> None:
    bits = stream(PROGRAMME * 8)
    cut = 2000
    found, finder = find(bits[:cut] + bits[cut + 37 :])
    assert finder.synchronized
    assert {tuple(data(g)) for g in found if None not in data(g)} <= set(PROGRAMME)
    assert None not in data(found[-1])


# --- what stations sent -------------------------------------------------------------------------
def words(groups: str) -> list[Data]:
    out = []
    for group in groups.split():
        a, b, c, d = (int(group[i : i + 4], 16) for i in range(0, 16, 4))
        out.append((a, b, c, d))
    return out


def listen(groups: Iterable[Data], station: Station | None = None, start: float = 0.0) -> Station:
    station = station or Station()
    for i, (a, b, c, d) in enumerate(groups):
        blocks = (Block(a), Block(b), Block(c), Block(d))
        station.update(Group(0, blocks, second_pi=c == a), start + i / enc.GROUPS_PER_S)
    return station


YLE_X3M = "62040130966B594C 6204013193CD4520 62040132E4725833 62040137966B4D20"  # Finland, 2016


def test_a_real_name() -> None:
    station = listen(words(YLE_X3M) * 3)
    assert (station.pi, station.name) == (0x6204, "YLE X3M")
    assert station.programme_type == 9
    assert programme_type(9, "RDS") == "Varied"
    assert (station.traffic_programme, station.traffic_announcement) == (False, True)
    assert station.music is False
    # Radio Krka, Slovenia: groups 0B
    krka = words("9423080000002020 9423080100004B52 9423080200004B41 9423080700002020")
    assert listen(krka * 3).name == "KRKA"


@pytest.mark.parametrize(
    ("groups", "text", "repeats"),
    [
        # JACK 96.9, Canada: an end mark
        ("C95424F04A41434B C95424F12039362E C95424F2390D0000", "JACK 96.9", 1),
        # Radio Grün-Weiß, Austria, 2021: filled up to 64 characters
        (
            "A959241046414E43 A959241159202D20 A9592412426F6C65 A9592413726F2020 "
            + " ".join(f"A959241{i:X}20202020" for i in range(4, 16)),
            "FANCY - Bolero",
            1,
        ),
        # Radio Krka: groups 2B
        (
            "9423280000005052 942328010000494A 9423280200004554 9423280300004E4F 9423280400002050 "
            "9423280500004F53 9423280600004C55 9423280700005341 9423280800004E4A 9423280900004520 "
            "9423280A00005241 9423280B00004449 9423280C00004120 9423280D00004B52 9423280E00004B41 "
            "9423280F00002020",
            "PRIJETNO POSLUSANJE RADIA KRKA",
            1,
        ),
        # Antenne Kärnten, Austria, 2021: nothing marks the end
        (
            "A5402540526F6262 A540254169652057 A5402542696C6C69 A5402543616D7320 "
            "A54025442D204665 A5402545656C2020",
            "Robbie Williams - Feel",
            2,
        ),
        # YLE Vega, Finland, 2016
        (
            "6205244056656761 62052441204B7691 620524426C6C2020 "
            + " ".join(f"6205244{i:X}20202020" for i in range(3, 16)),
            "Vega Kväll",
            1,
        ),
    ],
)
def test_real_texts(groups: str, text: str, repeats: int) -> None:
    sent = words(groups)
    station = listen(sent[:1] * 2)  # now it is known which station it is
    listen(sent[1:-1], station, 1)
    assert station.text is None  # not one that is incomplete
    station = listen(sent * repeats + sent[:1], listen(sent[:1] * 2), 1)
    assert station.text == text


def test_a_real_text_that_changes() -> None:
    first = words(
        "620221504749524C 6202215153272047 62022152454E4552 620221534154494F 620221544E202D20 "
        "6202215552756E20 6202215664657669 620221576C207275 620221586E0D2020"
    )
    second = words(
        "6202214050617061 620221416E616E61 62022142616D616E 62022143204B2D70 620221446F702D73 "
        "62022145686F770D"
    )
    station = listen(first * 2)
    assert station.text == "GIRLS' GENERATION - Run devil run"
    listen(second[:-1], station, 2)
    assert station.text == "GIRLS' GENERATION - Run devil run"  # until the new one is complete
    listen(second[-1:], station, 3)
    assert station.text == "Papananaaman K-pop-show"
    # Announced, and then nothing comes: the old one goes.
    listen(first[:1], station, 4)
    assert station.text is not None
    listen(first[:1], station, 15)
    assert station.text is None


@pytest.mark.parametrize(
    ("group", "when"),
    [
        ("D31441C1C3EF5AC4", "2017-04-04T23:43+02:00"),  # BR-Klassik
        ("D42A4541C86ED482", "2018-11-01T14:18+01:00"),  # 104.6 RTL
        ("456940DDCD923BAE", "2020-08-19T20:46-07:00"),  # KUFX
        ("22E14581C1E74280", "2016-07-18T20:10+00:00"),  # Vikerraadio
        ("F201441DD2996004", "2022-05-26T00:00+02:00"),
    ],
)
def test_real_clocks(group: str, when: str) -> None:
    station = listen(words(group) * 3)
    assert station.clock is not None
    assert station.clock.isoformat(timespec="minutes") == when
    (sent,) = words(group)
    kind = sent[1] >> 5 & 31
    made = enc.clock_group(sent[0], station.clock, programme_type=kind)
    # (Two of these stations announce traffic, which the encoder doesn't do here.)
    assert (made[0], made[1] | sent[1] & 0x41C, *made[2:]) == sent


def test_the_date_in_the_standard() -> None:
    # Annex G: 6 September 1982 is day 45218.
    group = enc.clock_group(PI, dt.datetime(1982, 9, 6, tzinfo=dt.UTC))
    assert (group[1] & 3) << 15 | group[2] >> 1 == 45218


def test_a_clock_that_makes_no_sense() -> None:
    pi, second, third, fourth = enc.clock_group(PI, dt.datetime(2026, 1, 1, tzinfo=dt.UTC))
    for bad in (
        (pi, second, third | 1, 0xF000),  # 31 h
        (pi, second, third, 63 << 6),  # 63 min
        (pi, second, third, 31),  # a time zone 15.5 hours away
        (pi, second & ~3, 0, 0),  # no date
        (pi, second & ~3, 2, 28 | 32),  # 14 hours before the first day
        (pi, second | 3, 0xFFFE, 28),  # the last day there is
    ):
        clock = listen([bad] * 3).clock
        assert clock is None or 1858 <= clock.year <= 2217
    assert fourth == 0


# --- names --------------------------------------------------------------------------------------
def test_a_name_must_come_twice() -> None:
    name = enc.name_groups(PI, NAME)
    # The first group only says which station it is, so one round is one group longer.
    station = listen(name + name)
    assert station.name is None
    assert listen(name + name + name[:1]).name == NAME
    # A part that is wrong once delays it, and is never shown.
    wrong = [*name[:2], (PI, name[2][1], 0, 0x5858), *name[3:]]
    station = Station()
    for i, group in enumerate(name + wrong + name * 3):
        listen([group], station, i * 0.0876)
        assert station.name in (None, NAME)
    assert station.name == NAME


def test_two_names_never_mix() -> None:
    """Whatever parts are lost while one name follows another."""
    rng = np.random.default_rng(5)
    a, b = enc.name_groups(PI, "AAAAAAAA"), enc.name_groups(PI, "BBBBBBBB")
    seen = set()
    for _ in range(300):
        station, now = Station(), 0.0
        for group in (a * 3 + b * 3) * 2:
            now += 1 / enc.GROUPS_PER_S
            if rng.random() < 0.7:
                listen([group], station, now)
            seen.add(station.name)
    assert seen == {None, "AAAAAAAA", "BBBBBBBB"}


def test_names_that_change() -> None:
    def show(*pieces: str, each: int = 12) -> tuple[Station, list[str | None]]:
        station, names, i = Station(), [], 0
        for piece in pieces:
            for _ in range(each):
                for group in enc.name_groups(PI, piece):
                    listen([group], station, i / enc.GROUPS_PER_S)
                    i += 1
            names.append(station.name)
        return station, names

    # Once is a new name, not a text.
    station, names = show("OLD NAME", "NEW NAME")
    assert names == ["OLD NAME", "NEW NAME"] and not station.name_changes
    # The name, with slogans in between
    station, names = show(*["RADIO X", "PLAYS", "RADIO X", "THE BEST"] * 3)
    assert station.name_changes
    assert set(names[4:]) == {"RADIO X"}
    # Nothing but slogans
    station, names = show(*["YOU ARE", "HEARING", "WORDS", "THAT GO", "ON"] * 3)
    assert station.name_changes
    assert names[5:] == ["YOU ARE", "HEARING", "WORDS", "THAT GO", "ON"] * 2
    # It stops.
    for i in range(400):
        listen([enc.name_groups(PI, "RADIO X")[i % 4]], station, 100 + i / enc.GROUPS_PER_S)
    assert not station.name_changes and station.name == "RADIO X"


def test_an_empty_name_is_none() -> None:
    assert listen(enc.name_groups(PI, "") * 4).name is None


def test_another_station_on_the_same_frequency() -> None:
    station = listen(PROGRAMME * 3)
    assert (station.name, station.text) == (NAME, TEXT)
    other = enc.name_groups(0x0F02, "OTHER") * 3
    # One group could be an error, or a moment of interference.
    listen(other[:1], station, 10)
    assert (station.pi, station.name) == (PI, NAME)
    # Two are a new station, and nothing is left of the old one.
    listen(other[1:2], station, 10.1)
    assert (station.pi, station.name, station.text) == (0x0F02, None, None)
    listen(other[2:], station, 10.2)
    assert station.name == "OTHER"
    # Both by turns: groups are never mixed.
    station, names = Station(), set()
    for i in range(400):
        group = enc.name_groups(PI, NAME)[i // 2 % 4] if i % 2 else other[i // 2 % 4]
        listen([group], station, i * 0.0876)
        names.add(station.name)
    assert names <= {None, NAME, "OTHER"}


def test_the_end_of_a_text_must_not_be_guessed() -> None:
    """Without an end mark, a lost last part would look like a shorter text."""
    text = enc.text_groups(PI, TEXT, end_mark=False)
    station = listen(text[:1] * 2)
    now = 1.0
    for lost in (True, True, True, False, False):
        for i, (a, b, c, d) in enumerate(text):
            now += 1 / enc.GROUPS_PER_S
            four = None if lost and i == len(text) - 1 else Block(d)
            station.update(Group(0, (Block(a), Block(b), Block(c), four)), now)
        assert station.text in (None, TEXT)
    assert listen(text[:1], station, now + 0.0876).text == TEXT


def test_repaired_blocks_are_not_trusted_at_once() -> None:
    station = listen(enc.name_groups(PI, NAME)[:1] * 2)

    def repaired(groups: list[Data]) -> None:
        for a, b, c, d in groups:
            station.update(Group(0, (Block(a), Block(b), Block(c), Block(d, repaired=True))), 1.0)

    repaired(enc.name_groups(PI, NAME) * 4)
    assert station.name is None
    text = enc.text_groups(PI, TEXT)
    repaired(text)
    assert station.text is None
    repaired(text)
    assert station.text == TEXT


# --- characters and types -----------------------------------------------------------------------
def test_characters() -> None:
    # From figure E.1 of the standard
    assert (
        decode(bytes([0x82, 0x91, 0x97, 0x99, 0x8D, 0xAB, 0xBB, 0xE1, 0xEB, 0xFB])) == "éäöüß$°ÅĆć"
    )
    assert decode(b"$^`~") == "¤―‖¯"
    for text in ("Déjà vu, señor? Größe, čaj, Øresund", "ŽĐ Ľ".replace("Ľ", "Ŀ")):
        assert decode(encode(text)) == text
    with pytest.raises(ValueError, match="no character"):
        encode("日")


def test_nothing_in_a_text_can_do_harm() -> None:
    text = decode(bytes(range(256)))
    assert len(text) == 255  # the soft hyphen
    assert all(c == " " or (c.isprintable() and not c.isspace()) for c in text)
    # Every value there is, in names and texts
    rng = np.random.default_rng(3)
    for _ in range(200):
        a, b, c, d = (int(x) for x in rng.integers(0, 65536, 4))
        station = listen([(a, b, c, d)] * 5)
        for value in (station.name, station.text):
            assert value is None or value.isprintable()
        assert station.text is None or len(station.text) <= 64


def test_types_of_programme() -> None:
    assert programme_type(10, "RDS") == "Pop music"
    assert programme_type(10, "RBDS") == "Country"
    assert programme_type(31, "RDS") == "Alarm"
    assert programme_type(0, "RDS") is None and programme_type(25, "RBDS") is None
    assert [region_for(us) for us in (0, 50, 75)] == ["RDS", "RDS", "RBDS"]


# --- the signal ---------------------------------------------------------------------------------
def repeat(groups: list[Data]) -> Callable[[int], Data]:
    return lambda number: groups[number % len(groups)]


@cache
def signal(
    seconds: float = 4.0, fs: float = FS, offset: float = 0.0, clock: float = 1.0, **options: Any
) -> ComplexArray:
    """A station. With ``clock`` other than 1, the dongle counts time wrongly."""
    settings = {"audio_hz": (440.0, 550.0), "side_hz": (880.0,), "power_dbfs": -10.0} | options
    station = FmStation(offset, rds=repeat(PROGRAMME), **settings)
    t = np.arange(round(seconds * fs)) / fs * clock
    return station.render(t, 0.0, fs).astype(np.complex64)


def noise(size: int, cnr_db: float, fs: float = FS, seed: int = 1) -> ComplexArray:
    """So much weaker than :func:`signal`, within the 200 kHz of a station."""
    rng = np.random.default_rng(seed)
    level = np.sqrt(10 ** ((-10 - cnr_db) / 10) * fs / CHANNEL_HZ / 2)
    out = level * (rng.standard_normal(size) + 1j * rng.standard_normal(size))
    return out.astype(np.complex64)


def receive(iq: ComplexArray, fs: float = FS, offset: float = 0.0) -> RdsReceiver:
    receiver = RdsReceiver(fs, offset)
    list(receiver.process(iq))
    list(receiver.flush())
    return receiver


def assert_received(receiver: RdsReceiver, seconds: float = 4.0, *, share: float = 0.98) -> None:
    station, groups = receiver.station, receiver.groups
    assert (station.pi, station.name, station.text) == (PI, NAME, TEXT)
    good = groups.received - groups.repaired - groups.rejected
    # About 4 blocks pass until the beginning is known, and at the end some don't make a group.
    assert good >= share * (seconds * BIT_RATE / 26 - 10)


def test_the_result_does_not_depend_on_blocks() -> None:
    iq = signal() + noise(signal().size, 17)
    whole = BitReceiver(FS)
    expected = whole.process(iq) + whole.flush()
    assert len(expected) > 4 * BIT_RATE - 60
    for size in (1, 977, 65_536):
        part = iq[: 20_000 if size == 1 else None]
        receiver = BitReceiver(FS)
        bits = [b for i in range(0, part.size, size) for b in receiver.process(part[i : i + size])]
        if size > 1:
            bits += receiver.flush()
            assert len(bits) == len(expected)
        assert [b for b, _ in bits] == [b for b, _ in expected[: len(bits)]]
        assert np.allclose([at for _, at in bits], [at for _, at in expected[: len(bits)]], atol=1)


def fitting_offset(fs: float) -> float:
    return min(fs / 2 - CHANNEL_HZ / 2, 300e3)


@pytest.mark.parametrize("fs", [225_001.0, 288e3, 300e3, 900_001.0, *SAMPLE_RATES])
def test_every_sample_rate(fs: float) -> None:
    offset = fitting_offset(fs)
    iq = signal(2.6, fs, offset) + noise(round(2.6 * fs), 30, fs)
    assert_received(receive(iq, fs, offset), 2.6)


def test_a_station_that_does_not_fit() -> None:
    with pytest.raises(ValueError, match="100 kHz on each side"):
        RdsReceiver(FS, 26e3)
    RdsReceiver(FS, 25e3)


@pytest.mark.parametrize("ppm", [-100, -30, 100])
def test_a_wrong_clock(ppm: int) -> None:
    # Of the dongle: at 100 MHz its tuning is off by as many times 100 Hz.
    iq = signal(offset=ppm * 100.0, clock=1 + ppm * 1e-6) + noise(signal().size, 25)
    assert_received(receive(iq))


@pytest.mark.parametrize(
    "options",
    [
        {"rds_phase": np.pi},  # the other way round
        {"rds_phase": 1.3},
        {"rds_error_hz": 6.0},
        {"rds_error_hz": -15.0},
        {"pilot": False, "side_hz": ()},
        {"rds_deviation_hz": 7.5e3, "audio_deviation_hz": 45e3},  # the most that is allowed
        {"audio_hz": (15e3,), "side_hz": (15e3,), "side_deviation_hz": 25e3,
         "audio_deviation_hz": 35e3},
        {"power_dbfs": -45.0},
    ],
    ids=str,
)  # fmt: skip
def test_stations_differ(options: dict[str, Any]) -> None:
    assert_received(receive(signal(**options)))


def test_lost_samples() -> None:
    iq = signal(8.0)
    receiver = RdsReceiver(FS)
    ends = [at for at in receiver.process(iq[:700_000])]
    known = (receiver.station.name, receiver.station.text)
    receiver.skip(12_345)
    names = set()
    for at in receiver.process(iq[712_345:]):
        ends.append(at)
        names.add(receiver.station.name)
    # What was known stays, and nothing was put together from both sides.
    assert known == (NAME, TEXT) and names == {NAME}
    assert receiver.station.text == TEXT
    assert receiver.groups.rejected <= 1
    # Time goes on correctly: groups end at the same points of their 87.6 ms.
    phases = np.array(ends) / FS * enc.GROUPS_PER_S % 1
    assert np.ptp(phases) < 0.01


def test_a_text_that_changes() -> None:
    names = enc.name_groups(PI, NAME)
    first = enc.programme(names, enc.text_groups(PI, "One song"))
    second = enc.programme(names, enc.text_groups(PI, "Another one", flag=True))
    groups = first * 4 + second * 4
    station = FmStation(0.0, rds=repeat(groups), power_dbfs=0)
    seconds = len(groups) / enc.GROUPS_PER_S
    iq = station.baseband(np.arange(round(seconds * FS)) / FS).astype(np.complex64)
    receiver, texts = RdsReceiver(FS), []
    for _ in receiver.process(iq):
        if receiver.station.text not in texts:
            texts.append(receiver.station.text)
    assert texts == [None, "One song", "Another one"]


@cache
def in_noise(cnr_db: float, seconds: float = 10.0) -> tuple[RdsReceiver, float | None, set[Any]]:
    iq = signal(seconds) + noise(round(seconds * FS), cnr_db)
    receiver, first, seen = RdsReceiver(FS), None, set()
    for at in receiver.process(iq):
        seen.add((receiver.station.name, receiver.station.text))
        if first is None and receiver.station.name:
            first = at / FS
    return receiver, first, seen


def test_noise() -> None:
    """With a good signal the name takes less than 3 s, and it appears from 18 dB."""
    receiver, first, _ = in_noise(25)
    assert first is not None and first < 3
    assert receiver.groups.quality > 0.99
    receiver, first, _ = in_noise(18)
    assert first is not None and first < 9
    assert 0.5 < receiver.groups.quality < 0.95
    assert receiver.groups.repaired > 50
    # Where it doesn't suffice, there is nothing, and never something wrong.
    for cnr_db in (18, 16, 15, 14, 12, 8):
        _, _, seen = in_noise(cnr_db)
        assert {name for name, _ in seen} <= {None, NAME}
        assert {text for _, text in seen} <= {None, TEXT}
    assert in_noise(12)[1] is None


def test_nothing_is_found_where_nothing_is() -> None:
    n = round(20 * FS)
    assert receive(noise(n, 0)).station.pi is None
    t = np.arange(n) / FS
    plain = FmTone(0.0, audio_hz=[392.0, 493.9]).baseband(t) * 0.3
    assert receive(plain.astype(np.complex64) + noise(n, 20)).station.pi is None
    # Stereo, but no RDS
    stereo = FmStation(0.0, side_hz=(700.0,), power_dbfs=0).baseband(t)
    assert receive(stereo.astype(np.complex64)).station.pi is None
    # A carrier without sound, and no signal at all
    assert receive(np.full(n // 4, 0.3 + 0.1j, np.complex64)).station.pi is None
    assert receive(np.zeros(n // 4, np.complex64)).station.pi is None


def test_no_station_in_random_bits() -> None:
    """Half an hour of what noise gives."""
    bits = np.random.default_rng(11).integers(0, 2, round(1800 * BIT_RATE)).tolist()
    finder, station = GroupFinder(), Station()
    for group in finder.process(zip(bits, range(len(bits)), strict=True)):
        station.update(group, group.at / BIT_RATE)
        assert station.name is None and station.text is None
    assert finder.quality < 0.1


def test_it_keeps_up() -> None:
    """Far from the limit even on a slow computer: here it takes 0.13 of the time."""
    fs = 2.4e6
    block = noise(32_768, 10, fs)
    receiver = RdsReceiver(fs, 250e3)
    list(receiver.process(block))
    begin = time.perf_counter()
    for _ in range(146):  # 2 s
        list(receiver.process(block))
    assert time.perf_counter() - begin < 1.2


# --- the simulated stations and the command -----------------------------------------------------
def same_radio(freq: float, fs: float) -> SyntheticSource:
    """Like ``simulated_radio``, whose noise is different each time, but always the same."""
    return SyntheticSource(fs, freq, default_scene(), noise_dbfs=-42, emulate_rtlsdr=True, seed=1)


def simulated(freq: float, seconds: float, fs: float = 1.024e6) -> list[dict[str, Any]]:
    """Everything the decoder reports."""
    source = same_radio(freq + 200e3, fs)
    decoder = create_decoder("rds", fs, offset_hz=-200e3)
    found = []
    for _ in range(round(seconds * fs / 65_536)):
        found += decoder.process(source.generate(65_536))
    return [d.fields for d in found]


def test_simulated_stations() -> None:
    last = simulated(94.9e6, 4)[-1]
    assert last["name"] == "CAFÉ SIM"
    assert last["text"] == "Déjà vu, señor? Größe, čaj, Øresund"
    assert last["programme_type_name"] == "Serious classical"
    assert last["traffic_programme"] is True
    mono = simulated(88.5e6, 4)[-1]
    assert (mono["name"], mono["programme_type_name"], mono["music"]) == ("MONO SIM", "News", False)
    assert mono["text"] is None
    assert simulated(99.5e6, 4) == []


def test_a_simulated_station_with_a_changing_name() -> None:
    found = simulated(104.3e6, 25)
    assert found[-1]["name_changes"] is True
    # "SLOGANS" comes when it is already clear that these are texts, and which one is the name.
    assert [f["name"] for f in found if f["name"]][-1] == "SIM FOUR"
    assert {f["name"] for f in found} == {None, "SIM FOUR", "SENDS"}


def test_the_strongest_simulated_station_has_everything() -> None:
    source = same_radio(100.1e6, FS)
    receiver = RdsReceiver(FS)
    texts: list[str | None] = []
    for _ in range(round(64 * FS / 65_536)):
        for _ in receiver.process(source.generate(65_536)):
            if receiver.station.text not in texts:
                texts.append(receiver.station.text)
    assert texts == [None, "This station is simulated", "Now: Sample Song - The Test Tones"]
    assert receiver.station.name == "SIM ONE"
    assert str(receiver.station.clock) == "2026-01-01 00:01:00+01:00"
    # The simulated dongle's DC spike lies on the station here, which costs a block now and then.
    assert receiver.groups.quality > 0.98


def test_the_simulated_signal_does_not_depend_on_blocks() -> None:
    def make(size: int) -> np.ndarray:
        source = same_radio(100.2e6, FS)
        return np.concatenate([source.generate(size) for _ in range(100_000 // size)])

    whole = make(100_000)
    for size in (1000, 12_500):
        np.testing.assert_allclose(make(size), whole, atol=1e-5)


def test_the_simulated_station_keeps_within_its_limits() -> None:
    """75 kHz of deviation, and 2 kHz of it for RDS."""
    fs = 480e3
    t = np.arange(round(fs)) / fs
    phases = {}
    for rds in (True, False):
        station = FmStation(0.0, side_hz=(880.0,), rds=repeat(PROGRAMME) if rds else None)
        phases[rds] = np.unwrap(np.angle(station.baseband(t)))
    deviation = {rds: np.diff(p) * fs / (2 * np.pi) for rds, p in phases.items()}
    assert np.abs(deviation[True]).max() < 75e3
    only = deviation[True] - deviation[False]
    assert 1.6e3 < np.abs(only).max() < 2.6e3


def test_fields_can_be_written_as_json() -> None:
    for a, b in pairwise(simulated(100.1e6, 3)):
        assert json.loads(json.dumps(a)) == a
        assert a != b


def test_decode_command(tmp_path: Path) -> None:
    fs = 1.024e6
    source = same_radio(94.9e6, fs)
    path = f"{tmp_path}/fm"
    with SigMFRecorder.from_source_info(path, source.info()) as rec:
        rec.write(source.generate(round(3 * fs)))

    def run(*options: str) -> str:
        result = CliRunner().invoke(app, ["decode", "rds", *options])
        assert result.exit_code == 0, result.output
        return result.stdout

    file = ("--file", f"{path}.sigmf-meta")
    found = [json.loads(line)["fields"] for line in run(*file, "--json").splitlines()]
    assert found[0]["pi"] == "0F03" and found[0]["name"] is None
    assert found[-1]["name"] == "CAFÉ SIM"
    assert "Serious classical" in run(*file)
    # Type 14 has another name in North America.
    assert "Jazz" in run(*file, "--preset", "fm_broadcast_us")
    assert "Jazz" in run(*file, "-O", "deemphasis_us=75")
    assert "SIM ONE" in run("--freq", "100.1M", "--simulate", "-t", "3s")
    with wave.open(f"{tmp_path}/x.wav", "wb") as sound:
        sound.setparams((1, 2, 48_000, 0, "NONE", ""))
        sound.writeframes(bytes(9600))
    wav = CliRunner().invoke(app, ["decode", "rds", "--file", f"{tmp_path}/x.wav"])
    assert wav.exit_code != 0 and "needs IQ" in wav.output


def test_a_text_with_markup_is_printed_as_it_is(tmp_path: Path) -> None:
    text = "[/] [red]not red"
    station = FmStation(
        0.0, rds=repeat(enc.programme(enc.name_groups(PI, NAME), enc.text_groups(PI, text)))
    )
    iq = station.baseband(np.arange(round(3 * FS)) / FS) * 0.5
    source = same_radio(100.1e6, FS)
    with SigMFRecorder.from_source_info(f"{tmp_path}/x", source.info()) as rec:
        rec.write(iq.astype(np.complex64))
    result = CliRunner().invoke(app, ["decode", "rds", "--file", f"{tmp_path}/x.sigmf-meta"])
    assert result.exit_code == 0
    assert text in result.output


def test_it_works_without_the_ui_packages() -> None:
    result = run_without_ui("decode", "rds", "--simulate", "-t", "2s", "--json")
    assert result.returncode == 0, result.stderr
    assert '"pi": "0F01"' in result.stdout
