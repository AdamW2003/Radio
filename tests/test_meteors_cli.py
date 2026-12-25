"""``radio meteors``."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from radiokit.cli.main import app
from radiokit.config.models import RadioSettings
from radiokit.meteors.transmitters import load_transmitters, user_transmitters_path
from radiokit.sinks import SigMFRecorder
from radiokit.sources.synthetic import SyntheticSource, simulated_radio

runner = CliRunner()


@pytest.fixture
def fast_radio(monkeypatch: pytest.MonkeyPatch) -> None:
    """The simulated radio, as fast as it can."""

    def source(settings: RadioSettings, simulate: bool, realtime: bool = True) -> SyntheticSource:
        assert simulate
        radio = simulated_radio(settings, realtime=False)
        radio.seed = 1
        return radio

    monkeypatch.setattr("radiokit.cli.main.live_source", source)


def test_lists_the_transmitters() -> None:
    result = runner.invoke(app, ["meteors", "--list"])
    assert result.exit_code == 0
    assert "graves" in result.output
    assert "off the" in result.output


@pytest.mark.usefixtures("fast_radio")
def test_prints_and_saves_echoes(tmp_path: Path) -> None:
    saved = tmp_path / "band"
    result = runner.invoke(
        app, ["meteors", "-T", "graves", "--simulate", "-t", "20s", "--save", str(saved)]
    )
    assert result.exit_code == 0, result.output
    assert result.output.count(" UTC ") == 3
    assert "3 echo(es)" in result.output

    again = runner.invoke(app, ["meteors", "-T", "graves", "--file", str(saved), "--json"])
    assert again.exit_code == 0, again.output
    echoes = [json.loads(line) for line in again.output.splitlines()]
    assert [e["shift_hz"] for e in echoes] == pytest.approx([-12, 20, 15], abs=3)
    meta = json.loads(saved.with_suffix(".sigmf-meta").read_text())
    assert meta["global"]["core:sample_rate"] == 16e3
    assert "core:geolocation" not in json.dumps(meta)


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ([], "choose a transmitter"),
        (["-T", "graves", "-f", "143.05M"], "choose a transmitter"),
        (["-T", "nowhere"], "available: graves"),
        (["-f", "5M"], "invalid frequency"),
        (["-T", "graves", "--file", "missing"], "missing"),
    ],
)
def test_says_what_is_wrong(args: list[str], message: str) -> None:
    result = runner.invoke(app, ["meteors", *args])
    assert result.exit_code == 1
    assert message in result.output


def test_refuses_a_recording_of_something_else(tmp_path: Path) -> None:
    with SigMFRecorder(tmp_path / "fm", sample_rate=256e3, center_freq=100e6) as recorder:
        recorder.write(np.zeros(1000, dtype=np.complex64))
    result = runner.invoke(app, ["meteors", "-T", "graves", "--file", str(tmp_path / "fm")])
    assert result.exit_code == 1
    assert "outside" in result.output


def test_users_add_and_replace_transmitters() -> None:
    path = user_transmitters_path()
    path.parent.mkdir(parents=True)
    path.write_text('[mine]\nname = "Mine"\nfreq = "50.1M"\n\n[graves]\nname = "G"\nfreq = 143e6\n')
    known = load_transmitters()
    assert known["mine"].own and known["mine"].freq == 50.1e6
    assert known["graves"].name == "G"
    assert known["brams"].source.startswith("https://brams")
    path.write_text('[mine]\nname = "Mine"\n')
    with pytest.raises(ValueError, match=r"invalid transmitter \[mine\]"):
        load_transmitters()
    assert "invalid transmitter" in runner.invoke(app, ["meteors", "--list"]).output


def test_built_in_transmitters_say_where_they_come_from() -> None:
    for t in load_transmitters().values():
        assert t.source.startswith("http") and t.checked and t.region and t.coverage, t.id
        assert t.position is not None and not t.own
