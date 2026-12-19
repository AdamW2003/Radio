"""Unit parsing, configuration models and presets."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from radiokit.config import RadioSettings, get_preset, load_presets
from radiokit.device import check_frequency, check_sample_rate
from radiokit.units import format_duration, format_freq, parse_duration, parse_freq, parse_rate


@pytest.mark.parametrize(
    ("text", "hz"),
    [
        ("100.1M", 100.1e6),
        ("433.92e6", 433.92e6),
        ("1090MHz", 1090e6),
        ("1090 mhz", 1090e6),
        ("500k", 500e3),
        ("7.1MHz", 7.1e6),
        ("1.2G", 1.2e9),
        ("12345", 12345.0),
        (".5M", 0.5e6),
        (88e6, 88e6),
    ],
)
def test_parse_freq(text: str, hz: float) -> None:
    assert parse_freq(text) == pytest.approx(hz)


@pytest.mark.parametrize("bad", ["", "abc", "100.1X", "1.2.3M"])
def test_parse_freq_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_freq(bad)


def test_parse_rate() -> None:
    assert parse_rate("2.4M") == 2.4e6
    assert parse_rate("2.048MS/s") == 2.048e6
    assert parse_rate("250ksps") == 250e3


@pytest.mark.parametrize(
    ("text", "s"),
    [("10s", 10), ("500ms", 0.5), ("1m30s", 90), ("2h", 7200), ("2.5", 2.5), ("1m", 60)],
)
def test_parse_duration(text: str, s: float) -> None:
    assert parse_duration(text) == pytest.approx(s)


def test_parse_duration_rejects() -> None:
    with pytest.raises(ValueError):
        parse_duration("ten seconds")


def test_format() -> None:
    assert format_freq(100.1e6) == "100.1 MHz"
    assert format_freq(500) == "500 Hz"
    assert format_duration(90) == "1m 30.0s"


def test_sample_rate_validation() -> None:
    check_sample_rate(2.4e6)
    check_sample_rate(250e3)
    with pytest.raises(ValueError):
        check_sample_rate(500e3)
    with pytest.warns(UserWarning):
        check_sample_rate(3.2e6)


def test_frequency_warning() -> None:
    check_frequency(100e6)
    with pytest.warns(UserWarning, match="direct"):
        check_frequency(7e6)
    check_frequency(7e6, direct_sampling=2)


def test_radio_settings_parse_strings() -> None:
    s = RadioSettings(center_freq="100.1M", sample_rate="2.048M", gain="38.6dB")
    assert s.center_freq == 100.1e6 and s.sample_rate == 2.048e6 and s.gain == 38.6
    assert RadioSettings(center_freq=1e8, gain="AGC").gain == "auto"
    assert RadioSettings(center_freq=1e8).bias_tee is False  # safety default
    with pytest.raises(ValidationError):
        RadioSettings(center_freq=1e8, sample_rate="500k")
    with pytest.raises(ValidationError):
        RadioSettings(center_freq=1e8, direct_sampling=3)
    with pytest.raises(ValidationError):
        RadioSettings(center_freq=1e8, unknown_field=1)


def test_builtin_presets_load() -> None:
    presets = load_presets()
    for name in ["fm_broadcast", "airband", "noaa_apt_137", "ism_433", "adsb_1090", "hf_direct"]:
        assert name in presets, name
        assert presets[name].radio.bias_tee is False
    assert presets["hf_direct"].radio.direct_sampling == 2
    assert presets["fm_broadcast"].demod is not None
    assert presets["fm_broadcast"].demod.mode == "wbfm"
    assert presets["ism_433"].decoder == "ook"


def test_unknown_preset() -> None:
    with pytest.raises(KeyError, match="available"):
        get_preset("nope")


def test_user_preset_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = tmp_path / "mine.toml"
    f.write_text(
        '[fm_broadcast]\nradio = { center_freq = "95.0M" }\n'
        '[my_station]\ndescription = "x"\n'
        'radio = { center_freq = "433.92M", sample_rate = "250k" }\n'
    )
    monkeypatch.setenv("RADIOKIT_PRESETS", str(f))
    presets = load_presets()
    assert presets["fm_broadcast"].radio.center_freq == 95e6
    assert presets["my_station"].radio.sample_rate == 250e3
