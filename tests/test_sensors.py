"""Wireless sensors: rtl_433 as another program, what it says, and ``radio sensors``."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from typer.testing import CliRunner

import fake_rtl433
from radiokit.cli.main import app
from radiokit.config.models import RadioSettings
from radiokit.sensors import BANDS, Band, Rtl433Error, SensorReceiver, custom_band, rtl433
from radiokit.sensors.bands import RATE, Channel, covers
from radiokit.sensors.encoder import thermometer_pulses, tyre_bits
from radiokit.sensors.message import Message, parse
from radiokit.sinks import SigMFRecorder
from radiokit.sources.synthetic import (
    SensorTraffic,
    SimulatedThermometer,
    SimulatedTyre,
    SyntheticSource,
    simulated_radio,
)

BAND = BANDS["433"]
runner = CliRunner()


def message(**fields: Any) -> Message | None:
    return parse(json.dumps({"model": "Test", "id": 1, **fields}))


def reading(name: str, value: float, **fields: Any) -> tuple[str, float, str]:
    """The only reading in a message with this field."""
    m = message(**{name: value}, **fields)
    assert m is not None
    [r] = m.readings.values()
    assert r.name in m.readings
    return r.name, r.value, r.unit


# -- units ---------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        ("temperature_C", 21.4, ("temperature", 21.4, "°C")),
        ("temperature_F", 68, ("temperature", 20, "°C")),
        ("temperature_F", -40, ("temperature", -40, "°C")),
        ("temperature_2_F", 212, ("temperature_2", 100, "°C")),
        ("setpoint_C", 19, ("setpoint", 19, "°C")),
        ("humidity", 47, ("humidity", 47, "%")),
        ("moisture", 30, ("moisture", 30, "%")),
        ("pressure_hPa", 1013.2, ("pressure", 1013.2, "hPa")),
        ("pressure_kPa", 101.3, ("pressure", 1013, "hPa")),
        ("pressure_inHg", 29.92, ("pressure", 1013.21, "hPa")),
        ("wind_avg_km_h", 36, ("wind_avg", 36, "km/h")),
        ("wind_avg_m_s", 10, ("wind_avg", 36, "km/h")),
        ("wind_max_mi_h", 10, ("wind_max", 16.09, "km/h")),
        ("wind_dir_deg", 270, ("wind_dir", 270, "°")),
        ("rain_mm", 12.7, ("rain", 12.7, "mm")),
        ("rain_in", 0.5, ("rain", 12.7, "mm")),
        ("rain_rate_in_h", 1, ("rain_rate", 25.4, "mm/h")),
        ("light_klx", 1.5, ("light", 1500, "lx")),
        ("power_kW", 2.5, ("power", 2500, "W")),
        ("power_W", 80, ("power", 80, "W")),
        ("energy_kWh", 0.123, ("energy", 0.123, "kWh")),
        ("current_1_A", 0.62, ("current_1", 0.62, "A")),
        ("depth_cm", 88, ("depth", 88, "cm")),
        ("volume_m3", 1.234, ("volume", 1.234, "m³")),
        ("co2_ppm", 612, ("co2", 612, "ppm")),
        ("pm2_5_ug_m3", 7, ("pm2_5", 7, "µg/m³")),
    ],
)
def test_units(name: str, value: float, expected: tuple[str, float, str]) -> None:
    got = reading(name, value)
    assert (got[0], got[2]) == (expected[0], expected[2])
    assert got[1] == pytest.approx(expected[1])


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("pressure_kPa", 240),
        ("pressure_PSI", 34.809),
        ("pressure_bar", 2.4),
        ("pressure_hPa", 2400),
    ],
)
def test_the_pressure_of_tyres_is_in_bar(name: str, value: float) -> None:
    assert reading(name, value, type="TPMS") == ("pressure", 2.4, "bar")


def test_a_unit_is_never_guessed() -> None:
    m = message(pressure=2.4, current=0.62, temperature_C=20, type="TPMS")
    assert m is not None
    assert list(m.readings) == ["temperature"]
    assert m.others == {"pressure": "2.4", "current": "0.62"}  # as they came


# -- what is let through -------------------------------------------------------------------------
def test_reads_a_tyre_sensor() -> None:
    m = parse(json.dumps(fake_rtl433.TYRE))
    assert m is not None
    assert m.key == ("Ford", "f0000001", None)
    assert m.type == "tyre"
    assert m.readings["pressure"].value == pytest.approx(2.396)
    assert m.readings["temperature"].value == 21
    assert m.flags == (("Moving", True, False),)
    assert (m.freq, m.signal_db, m.snr_db) == (433_914_000, -20.1, 29.9)
    assert (m.battery, m.checked) == (None, "CHECKSUM")
    assert m.others == {"learn": "0", "unknown": "00", "unknown_3": "2"}


def test_reads_a_thermometer() -> None:
    m = parse(json.dumps(fake_rtl433.WEAK_BATTERY))
    assert m is not None
    assert m.key == ("Nexus-TH", "195", "2")
    assert (m.type, m.battery, m.checked) == ("weather", 0, None)


def test_warns_of_a_leak() -> None:
    m = message(type="TPMS", pressure_kPa=100, fast_leak=1)
    assert m is not None
    assert m.flags == (("Fast leak", True, True),)
    m = message(model="Govee-Water", event="Water Leak")
    assert m is not None
    assert m.type == "home"


def test_raw_codes_are_left_out() -> None:
    m = message(
        temperature_C=20, code="a1b2c3", codes=["{36}5a80d6f2f"], data="ffee", raw_msg="0102",
        payload="77", msg_data="00", rolling_code=5, encrypted="aa", encr=1, extradata="12",
        something="0123456789abcdef0123", note="{65}0123456789abcdef0",
    )  # fmt: skip
    assert m is not None
    assert m.others == {}


@pytest.mark.parametrize(
    "fields",
    [
        fake_rtl433.KEY,
        {"model": "Generic-Remote", "id": 1, "cmd": 3, "tristate": "ZZ0F"},
        {"model": "Doorbell", "id": 1, "button": 1, "battery_ok": 1, "battery_mV": 2900},
        {"model": "ERT-SCM", "id": 1, "consumption_data": 1234, "energy_kWh": 5},
        {"model": "Wireless-MBus", "id": 1, "volume_m3": 5.5},
        {"temperature_C": 20},
        {"model": 5, "temperature_C": 20},
        {"model": "", "temperature_C": 20},
    ],
)
def test_what_is_no_sensor_is_left_out(fields: dict[str, Any]) -> None:
    assert parse(json.dumps(fields)) is None


@pytest.mark.parametrize(
    "line",
    [
        b"", b"{", b"null", b"[1]", b'"text"', b"\xff\xfe\x00", b"[" * 5000, b"1" * 6000,
        b'{"model": "X", "temperature_C": NaN}', b'{"model": "X", "temperature_C": 1e999}',
        b'{"model": "X", "temperature_C": "warm"}', b'{"model": "X", "temperature_C": [1]}',
        b'{"model": "X", "temperature_C": true}', b'{"model": "X", "temperature_C": {"a": 1}}',
        b'{"model": "X", "temperature_C": 1' + b"0" * 400 + b"}",
    ],
)  # fmt: skip
def test_nonsense_is_left_out(line: bytes) -> None:
    m = parse(line)
    assert m is None or not m.readings


def test_the_number_and_length_of_fields_is_limited() -> None:
    fields = {f"temperature_{i}_C": i for i in range(200)}
    m = message(model="M" * 500, id="\x1b[31m\u202e" + "9" * 500, channel=None, **fields)
    assert m is not None
    assert len(m.model) == 64
    assert m.id is not None
    assert m.id.isprintable()
    assert len(m.id) == 32
    assert len(m.readings) == 40
    m = message(temperature_C=20, note="<b>\n" * 100, **{"bad name<": 1, "x" * 90: 1})
    assert m is not None
    assert m.others == {"note": ("<b>" * 100)[:64]}  # (browsers get it as text)


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"temperature_C": 20, "humidity": 50}, "weather"),
        ({"rain_mm": 3}, "weather"),
        ({"moisture": 30, "temperature_C": 12}, "home"),
        ({"detect_wet": 0}, "home"),
        ({"model": "Thermopro-BBQ", "temperature_1_C": 80}, "home"),
        ({"power_W": 100}, "energy"),
        ({"current": 0.62}, "energy"),
        ({"depth_cm": 80, "temperature_C": 9}, "energy"),
        ({"voltage_V": 12.4}, "other"),
    ],
)
def test_types(fields: dict[str, Any], expected: str) -> None:
    m = message(**fields)
    assert m is not None
    assert m.type == expected


#: Names as rtl_433 25.12 lists them.
@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Generic Remote SC226x EV1527", True),
        ("Ford Car Key", True),
        ("Security+ 2.0 (Keyfob)", True),
        ("Microchip HCS200/HCS300 KeeLoq Hopping Encoder based remotes", True),
        ("Linear Megacode Garage/Gate Remotes", True),
        ("Honeywell Door/Window Sensor, 2Gig DW10/DW11, RE208 repeater", True),
        ("Yale HSA (Home Security Alarm), YES-Alarmkit", True),
        ("Kerui PIR / Contact Sensor", True),
        ("Wireless M-Bus, Mode C&T, 100kbps (-f 868.95M -s 1200k)", True),
        ("ERT Standard Consumption Message (SCM)", True),
        ("Landis & Gyr Gridstream Power Meters 9.6k", True),
        ("Ford TPMS", False),
        ("BMW Gen4-Gen5 TPMS and Audi TPMS Pressure Alert, multi-brand HUF/Beru, Audi", False),
        ("Hyundai WS SENZOR Remote Temperature Sensor", False),
        ("Oregon Scientific SL109H Remote Thermal Hygro Sensor", False),
        ("ThermoPro TP28b Super Long Range Wireless Meat Thermometer for Smoker BBQ Grill", False),
        ("Govee Water Leak Detector H5054, Door Contact Sensor B5023", False),
        ("Ambient Weather F007TH, TFA 30.3208.02, SwitchDocLabs F016TH temperature sensor", False),
        ("Homelead HG9901 (Geevon, Dr.Meter) soil moisture/temp/light level sensor", False),
        ("Ambient Weather WH31L (FineOffset WH57) Lightning-Strike sensor", False),
        ("Efergy e2 classic", False),
    ],
)
def test_which_decoders_are_switched_off(name: str, expected: bool) -> None:
    assert rtl433.unwanted(name) == expected


# -- the band ------------------------------------------------------------------------------------
def test_which_bands_are_received() -> None:
    for band in BANDS.values():
        assert covers(band, band.center, RATE)
        assert covers(band, band.freq, 250e3)
        assert not covers(band, band.freq + 1e6, RATE)
    with pytest.raises(ValueError, match="outside"):
        Channel(BAND, 868.3e6, RATE)


def tone_level(channel: Channel, hz: float, rate: float) -> tuple[float, float]:
    """Level in dB and frequency of what comes out for a tone beside the center."""
    x = np.exp(2j * np.pi * hz * np.arange(200_000) / rate).astype(np.complex64)
    y = channel.process(x)[1000:]
    spectrum = np.abs(np.fft.fft(y)) / y.size
    at = int(np.argmax(spectrum))
    freq = float(np.fft.fftfreq(y.size, 1 / channel.rate)[at])
    return 20 * np.log10(max(float(np.sqrt(np.mean(np.abs(y) ** 2))), 1e-9)), freq


@pytest.mark.parametrize("band", ["433", "868"])
def test_the_band_is_shifted_and_filtered(band: str) -> None:
    b = BANDS[band]

    def level(offset: float) -> tuple[float, float]:
        return tone_level(Channel(b, b.center, RATE), b.freq + offset - b.center, RATE)

    edge = 100e3 if band == "433" else 200e3
    for offset in (-edge, 5e3, edge):
        db, freq = level(offset)
        assert abs(db) < 1
        assert freq == pytest.approx(offset, abs=50)
    assert level(b.center - b.freq)[0] < -45  # the DC spike is gone
    assert level(b.center - b.freq + 200e3)[0] < -45


def test_blocks_of_any_size_give_the_same(rng: np.random.Generator) -> None:
    x = simulated_radio(RadioSettings(center_freq=BAND.center, sample_rate=RATE), False).generate(
        60_000
    )
    whole = Channel(BAND, BAND.center, RATE).process(x)
    channel, parts, at = Channel(BAND, BAND.center, RATE), [], 0
    while at < x.size:
        n = int(rng.choice([1, 7, 500, 9000]))
        parts.append(channel.process(x[at : at + n]))
        at += n
    np.testing.assert_allclose(np.concatenate(parts), whole, atol=1e-5)


def test_recordings_right_on_the_band_lose_their_dc_spike() -> None:
    channel = Channel(BAND, BAND.freq, 250e3)
    assert channel.rate == 250e3
    y = channel.process(np.full(250_000, 0.1 + 0.05j, np.complex64))
    assert abs(y[-1]) < 1e-3


# -- the simulated sensors -----------------------------------------------------------------------
def test_encoder() -> None:
    pulses = thermometer_pulses(0x5A, -2.5, 47, channel=2, battery_ok=False, repeats=2)
    assert len(pulses) == 2 * 37
    pauses = np.diff([on for on, _ in pulses])[:36] - 0.5e-3
    bits = "".join("1" if p > 1.5e-3 else "0" for p in pauses)
    assert bits == f"{0x5A:08b}" + "00" + "01" + f"{4096 - 25:012b}" + "1111" + f"{47:08b}"
    bits = tyre_bits(0x1A2B3C4D, 32 / 14.503773773, 25)
    assert int(bits[:16], 2) == 0x5556
    pairs = [bits[i : i + 2] for i in range(16, 144, 2)]
    data = int("".join({"10": "1", "01": "0"}[p] for p in pairs), 2).to_bytes(8, "big")
    assert data[:7] == bytes([0x1A, 0x2B, 0x3C, 0x4D, 128, 81, 0x46])
    assert data[7] == sum(data[:7]) & 0xFF
    with pytest.raises(ValueError, match="pressure"):
        tyre_bits(1, 9.9, 20)
    with pytest.raises(ValueError, match="channel"):
        thermometer_pulses(1, 20, 50, channel=4)


# -- running the program -------------------------------------------------------------------------
Install = Callable[..., str]


@pytest.fixture
def install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Install:
    """Puts the stand-in in the place of rtl_433."""
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    return lambda **behavior: fake_rtl433.install(tmp_path / "bin", **behavior)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def signal_of(seconds: float) -> np.ndarray:
    return np.zeros(round(seconds * RATE), np.complex64)


def wait_for(receiver: SensorReceiver, seconds: float = 10) -> list[Message]:
    """Messages that come without the input having ended."""
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if found := receiver.process(signal_of(0.001)):
            return found
        time.sleep(0.01)
    raise AssertionError("no message")


def test_how_it_is_started(install: Install, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MQTT_PASSWORD", "secret")
    program = install()
    receiver = SensorReceiver(BAND, BAND.center, RATE)
    receiver.process(signal_of(0.1))
    receiver.close()
    [call] = fake_rtl433.calls(program)
    args = call["args"]
    assert args[0] == "-c"  # or it would look for settings of the user and the system
    assert call["settings"] == ""
    options = list(zip(args[2::2], args[3::2], strict=True))
    assert ("-r", "cs16:-") in options  # so it never opens a dongle
    assert ("-s", "256000") in options
    assert ("-f", "433920000") in options
    assert [value for name, value in options if name == "-F"] == ["json"]  # no MQTT, no HTTP
    assert [value for name, value in options if name == "-R"] == ["-1", "-30", "-93"]
    assert set(call["env"]) <= {
        "PATH", "HOME", "XDG_CONFIG_HOME", "APPDATA", "TMPDIR", "LD_LIBRARY_PATH", "LC_CTYPE",
        "PWD", "DYLD_LIBRARY_PATH", "SYSTEMROOT", "SHLVL", "_",
    }  # fmt: skip
    assert call["env"]["HOME"] == call["cwd"] != str(Path.home())
    assert not Path(call["cwd"]).exists()  # nothing stays behind
    assert not alive(call["pid"])


def test_the_rate_that_rtl_433_would_ignore(tmp_path: Path) -> None:
    program = rtl433.Program("rtl_433", "25.12", ())

    def rate(freq: float, given: float) -> str:
        command = rtl433.Rtl433.command(program, freq, given, tmp_path)
        return command[command.index("-s") + 1]

    assert rate(868.3e6, 250e3) == "250001"
    assert rate(868.3e6, 512e3) == "512000"


def test_messages_come_while_receiving(install: Install) -> None:
    install(traffic=[(0.05, 1e9, fake_rtl433.TYRE)])
    receiver = SensorReceiver(BAND, BAND.center, RATE)
    assert [m.model for m in wait_for(receiver)] == ["Ford"]
    receiver.close()


def test_the_last_messages_come_at_the_end(install: Install) -> None:
    install(traffic=[(0.1, 1e9, fake_rtl433.TYRE)])
    receiver = SensorReceiver(BAND, BAND.center, RATE)
    found = receiver.process(signal_of(0.2)) + receiver.finish()
    assert [m.id for m in found] == ["f0000001"]
    assert receiver.finish() == []
    receiver.close()


def test_lost_samples_become_silence(install: Install, tmp_path: Path) -> None:
    install(keep=True)
    receiver = SensorReceiver(BAND, BAND.center, RATE)
    receiver.skip(500)  # nothing to keep apart yet
    loud = np.exp(-2j * np.pi * 250e3 / RATE * np.arange(round(0.1 * RATE))).astype(np.complex64)
    receiver.process(loud)
    receiver.skip(round(0.2 * RATE))
    receiver.process(loud)
    receiver.skip(round(9 * RATE))  # at most half a second of silence
    receiver.finish()
    samples = np.fromfile(tmp_path / "bin" / "samples.cs16", "<i2").reshape(-1, 2)
    level = np.abs(samples).max(axis=1)
    at = lambda s: round(s * 256_000)  # noqa: E731
    assert samples.shape[0] == pytest.approx(at(0.9), abs=10)
    assert level[at(0.05)] > 30_000
    assert not level[at(0.101) : at(0.299)].any()
    assert level[at(0.35)] > 30_000
    assert not level[at(0.401) :].any()


def test_starts_again_after_a_crash_and_then_gives_up(
    install: Install, caplog: pytest.LogCaptureFixture
) -> None:
    program = install(crash_after=0.1, traffic=[(0.05, 1e9, fake_rtl433.TYRE)])
    now = [100.0]
    receiver = SensorReceiver(BAND, BAND.center, RATE, clock=lambda: now[0])

    def until_it_fails() -> list[Message]:
        found = []
        for _ in range(1000):
            found += receiver.process(signal_of(0.05))
            if receiver.problem:
                return found
            time.sleep(0.005)
        raise AssertionError("it didn't fail")

    with caplog.at_level(logging.DEBUG):
        assert [m.model for m in until_it_fails()] == ["Ford"]  # said before the crash
        assert receiver.problem is not None
        assert "Segmentation fault" in receiver.problem
        assert receiver.process(signal_of(0.05)) == []  # not at once
        assert len(fake_rtl433.calls(program)) == 1
        for attempt, wait in enumerate((1, 5, 30), 2):
            now[0] += wait + 0.1
            assert receiver.problem
            receiver.process(signal_of(0.001))
            assert receiver.problem is None
            until_it_fails()
            assert len(fake_rtl433.calls(program)) == attempt
        assert receiver.gave_up
        now[0] += 1000
        receiver.process(signal_of(0.05))
        assert len(fake_rtl433.calls(program)) == 4
    assert "f0000001" not in caplog.text  # nothing about what was received
    assert not any(alive(call["pid"]) for call in fake_rtl433.calls(program))


def test_a_program_that_hangs_is_ended(install: Install, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rtl433.Rtl433.__init__, "__defaults__", (0.3,))
    program = install(hang_after=0.05, stubborn=True)
    monkeypatch.setattr(rtl433, "_STOP_TIMEOUT_S", 0.3)
    receiver = SensorReceiver(BAND, BAND.center, RATE)
    began = time.monotonic()
    while receiver.problem is None:
        receiver.process(signal_of(0.1))
        assert time.monotonic() - began < 10
    assert "respond" in receiver.problem
    [call] = fake_rtl433.calls(program)
    assert not alive(call["pid"])
    receiver.close()


def test_endless_lines_and_nonsense_are_survived(install: Install) -> None:
    install(
        flood_after=0.1,
        traffic=[
            (0.02, 1e9, "Warning: not JSON"),
            (0.05, 1e9, '{"model": "X", "temper'),
            (0.3, 1e9, fake_rtl433.TYRE),
        ],
    )
    receiver = SensorReceiver(BAND, BAND.center, RATE)
    found = []
    for _ in range(5):
        found += receiver.process(signal_of(0.1))
    found += receiver.finish()
    assert [m.model for m in found] == ["Ford"]
    assert receiver.malformed == 2  # one that is no JSON, and one that is too long


def test_what_can_go_wrong_at_the_start(
    install: Install, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program = Path(install(decoders="Something else"))
    with pytest.raises(Rtl433Error, match="not supported"):
        rtl433.examine(str(program))
    program.write_text("no program")
    with pytest.raises(Rtl433Error, match="could not be started"):
        rtl433.examine(str(program))
    program.unlink()
    with pytest.raises(Rtl433Error, match="could not be started"):
        rtl433.examine(str(program))
    monkeypatch.setenv("PATH", str(tmp_path))
    receiver = SensorReceiver(BAND, BAND.center, RATE)
    assert receiver.process(signal_of(0.1)) == []
    assert receiver.problem is not None
    assert "sudo apt install rtl-433" in receiver.problem
    receiver.close()


# -- radio sensors -------------------------------------------------------------------------------
@pytest.fixture
def fast_radio(monkeypatch: pytest.MonkeyPatch) -> None:
    """The simulated radio, as fast as it can."""

    def source(settings: RadioSettings, simulate: bool, realtime: bool = True) -> SyntheticSource:
        assert simulate
        return simulated_radio(settings, realtime=False)

    monkeypatch.setattr("radiokit.cli.main.live_source", source)


@pytest.mark.usefixtures("fast_radio")
def test_command(install: Install) -> None:
    install()
    result = runner.invoke(app, ["sensors", "--simulate", "-t", "4s"], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    assert "Listening for sensors on 433.92 MHz" in result.output
    assert "Nexus-TH 90 channel 1: temperature 18.5 °C, humidity 60 %" in result.output
    assert "pressure 2.40 bar (34.8 psi), temperature 21 °C, moving" in result.output
    assert "2 message(s) from 2 sensor(s)" in result.output


@pytest.mark.usefixtures("fast_radio")
def test_command_with_json(install: Install) -> None:
    install()
    result = runner.invoke(app, ["sensors", "--simulate", "-t", "4s", "--json"])
    tyre = json.loads(result.output.splitlines()[-1])
    assert tyre["readings"]["pressure"] == {"value": 2.396, "unit": "bar"}
    assert "8b4d46" not in result.output


def test_command_says_what_to_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    result = runner.invoke(app, ["sensors", "--simulate"])
    assert result.exit_code == 1
    assert "sudo apt install rtl-433" in " ".join(result.output.split())


def test_command_refuses_what_makes_no_sense(install: Install, tmp_path: Path) -> None:
    install()
    assert "unknown band" in runner.invoke(app, ["sensors", "-b", "27", "--simulate"]).output
    with SigMFRecorder(tmp_path / "fm", 1.024e6, 100e6) as recorder:
        recorder.write(signal_of(0.1))
    result = runner.invoke(app, ["sensors", "--file", str(tmp_path / "fm.sigmf-meta")])
    assert result.exit_code == 1
    assert "none of the usual bands" in " ".join(result.output.split())


@pytest.mark.usefixtures("fast_radio")
def test_command_explains_a_crash(install: Install) -> None:
    install(crash_after=0.2)
    result = runner.invoke(app, ["sensors", "--simulate", "-t", "3s"])
    assert result.exit_code == 1
    assert "ended unexpectedly" in " ".join(result.output.split())


# -- the real program ----------------------------------------------------------------------------
real = pytest.mark.skipif(rtl433.find() is None, reason="rtl_433 is not installed")

SENSORS = [
    SimulatedThermometer(0x5A, 1, 18.5, 60, offset_hz=12e3, first_s=1.0),
    SimulatedThermometer(0xC3, 2, -4.0, 82, battery_ok=False, first_s=2.3, offset_hz=-25e3),
    SimulatedTyre(0xF0000001, 2.4, 21, first_s=0.6, offset_hz=-8e3),
    SimulatedTyre(0xF0000002, 1.7, -5, first_s=3.6, offset_hz=30e3),
]


def decode(
    center: float, rate: float, blocks: Callable[[], int], band: Band = BAND, **kw: Any
) -> dict[Any, Message]:
    source = SyntheticSource(
        rate, center, [SensorTraffic(band.freq, SENSORS)], noise_dbfs=-42, emulate_rtlsdr=True, **kw
    )
    receiver = SensorReceiver(band, center, rate)
    found, left = [], round(4.2 * rate)
    while left > 0:
        n = min(left, blocks())
        found += receiver.process(source.generate(n))
        left -= n
    found += receiver.finish()
    assert receiver.problem is None
    assert receiver.malformed == 0
    return {m.key: m for m in found}


@real
@pytest.mark.parametrize(
    ("center", "rate"),
    [(BAND.center, RATE), (BAND.freq, 250e3), (433.5e6, 2.4e6)],
    ids=["as tuned by radiokit", "recorded on the band", "recorded with more around"],
)
def test_the_real_one_decodes_the_simulated_sensors(center: float, rate: float) -> None:
    found = decode(center, rate, lambda: 65_536)
    assert set(found) == {
        ("Nexus-TH", "90", "1"), ("Nexus-TH", "195", "2"),
        ("Ford", "f0000001", None), ("Ford", "f0000002", None),
    }  # fmt: skip
    warm, cold = found["Nexus-TH", "90", "1"], found["Nexus-TH", "195", "2"]
    assert warm.readings["temperature"].value == 18.5
    assert warm.readings["humidity"].value == 60
    assert (warm.battery, cold.battery) == (1, 0)
    assert cold.readings["temperature"].value == pytest.approx(-4, abs=0.15)  # it rises slowly
    good, flat = found["Ford", "f0000001", None], found["Ford", "f0000002", None]
    assert good.readings["pressure"].value == pytest.approx(2.4, abs=0.01)
    assert good.readings["temperature"].value == 21
    assert flat.readings["pressure"].value == pytest.approx(1.7, abs=0.01)
    assert good.type == "tyre"
    assert warm.freq == pytest.approx(BAND.freq + 12e3, abs=10e3)


@real
@pytest.mark.parametrize(
    ("band", "rate"),
    [("868", RATE), ("915", RATE), ("868", 1e6), ("915", 250e3), ("315", RATE), ("315", 250e3)],
)
def test_the_real_one_decodes_in_every_band(band: str, rate: float) -> None:
    where = BANDS[band]
    # (Recordings of others are often made right on the band, at 250 kS/s or 1 MS/s.)
    center = where.center if rate == RATE else where.freq
    found = decode(center, rate, lambda: 65_536, where)
    assert len(found) == 4
    warm = found["Nexus-TH", "90", "1"]
    assert warm.readings["temperature"].value == 18.5
    assert warm.freq == pytest.approx(where.freq + 12e3, abs=20e3)


@real
def test_the_real_one_doesnt_mind_the_size_of_blocks(rng: np.random.Generator) -> None:
    sizes = lambda: int(rng.choice([100, 3000, 50_000, 300_000]))  # noqa: E731
    assert len(decode(BAND.center, RATE, sizes)) == 4


@real
def test_the_real_one_ignores_settings_of_the_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    written = tmp_path / "written.json"
    for folder in (tmp_path, tmp_path / "rtl_433", tmp_path / ".config" / "rtl_433"):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "rtl_433.conf").write_text(f"output json:{written}\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    receiver = SensorReceiver(BAND, BAND.center, RATE)
    receiver.process(signal_of(0.5))
    receiver.finish()
    assert not written.exists()


@real
def test_remote_controls_are_switched_off_in_the_real_one() -> None:
    path = rtl433.find()
    assert path is not None
    program = rtl433.examine(path)
    assert program.version is not None
    assert re.match(r"\d+\.\d+", program.version)
    assert {1, 15, 30} <= set(program.switched_off)  # remote controls
    assert not {19, 88, 89, 90} & set(program.switched_off)  # the thermometer and tyres


def test_a_custom_band() -> None:
    band = custom_band(434.4e6)
    assert (band.id, band.name) == ("custom", "434.4 MHz")
