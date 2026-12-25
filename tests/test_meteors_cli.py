"""``radio meteors``."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from radiokit.cli.main import app
from radiokit.config.models import RadioSettings
from radiokit.meteors.simulation import echo_traffic
from radiokit.meteors.transmitters import load_transmitters, user_transmitters_path
from radiokit.sinks import SigMFRecorder
from radiokit.sources.file import FileSource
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
    result = runner.invoke(app, ["meteors", "--list"], env={"COLUMNS": "200"})
    assert result.exit_code == 0
    assert "graves" in result.output
    assert "switched" in result.output
    assert "--fm" in result.output


def test_ranks_for_the_stored_location_without_telling_it() -> None:
    path = user_transmitters_path().parent / "station.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"location": {"latitude": 34.7, "longitude": 135.5}}')  # Osaka
    result = runner.invoke(app, ["meteors", "--list"], env={"COLUMNS": "200"})
    assert result.exit_code == 0
    assert result.output.index("jj1rlq") < result.output.index("graves")
    assert "calculated" in result.output
    assert "km" not in result.output and "135" not in result.output.replace("135 cm", "")


@pytest.mark.usefixtures("fast_radio")
def test_prints_and_saves_echoes(tmp_path: Path) -> None:
    saved = tmp_path / "band"
    result = runner.invoke(
        app, ["meteors", "-T", "graves", "--simulate", "-t", "20s", "--save", str(saved)]
    )
    assert result.exit_code == 0, result.output
    assert result.output.count(" UTC ") == 3
    assert "3 probable meteor(s) and 0 other" in result.output

    again = runner.invoke(app, ["meteors", "-T", "graves", "--file", str(saved), "--json"])
    assert again.exit_code == 0, again.output
    echoes = [json.loads(line) for line in again.output.splitlines()]
    assert [e["type"] for e in echoes] == ["short", "short", "long"]
    assert all(e["probable_meteor"] and e["reason"] for e in echoes)
    assert [e["shift_hz"] for e in echoes] == pytest.approx([-12, 20, 15], abs=3)
    meta = json.loads(saved.with_suffix(".sigmf-meta").read_text())
    assert meta["global"]["core:sample_rate"] == 16e3
    assert "core:geolocation" not in json.dumps(meta)


@pytest.mark.usefixtures("fast_radio")
def test_a_recording_with_a_gap_has_the_right_times(tmp_path: Path) -> None:
    whole, cut = tmp_path / "whole", tmp_path / "cut"
    arguments = ["meteors", "-T", "graves"]
    runner.invoke(app, [*arguments, "--simulate", "-t", "20s", "--save", str(whole)])
    # The same without what came between 7 and 10 s.
    recording = FileSource(whole)
    samples = np.concatenate(list(recording.stream(16_000)))
    begin = recording.recording.datetime
    with SigMFRecorder(cut, 16e3, 143.05e6, datatype="ci16_le") as recorder:
        recorder.write(samples[: 7 * 16_000])
        recorder.on_dropped(recorder.samples_written, 3 * 16_000)
        recorder.write(samples[10 * 16_000 :])
    meta = json.loads(cut.with_suffix(".sigmf-meta").read_text())
    meta["captures"][0]["core:datetime"] = begin
    cut.with_suffix(".sigmf-meta").write_text(json.dumps(meta))

    def times(path: Path) -> list[float]:
        output = runner.invoke(app, [*arguments, "--file", str(path), "--json"]).output
        echoes = [json.loads(line) for line in output.splitlines()]
        return [dt.datetime.fromisoformat(e["time"]).timestamp() for e in echoes]

    expected = times(whole)
    assert len(expected) == 3
    assert times(cut) == pytest.approx(expected, abs=0.05)


@pytest.mark.usefixtures("fast_radio")
def test_listens_to_a_distant_broadcast_station() -> None:
    result = runner.invoke(app, ["meteors", "-f", "76.5M", "--fm", "--simulate", "-t", "9s"])
    assert result.exit_code == 0, result.output
    assert "1 probable meteor(s)" in result.output


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ([], "choose a transmitter"),
        (["-T", "graves", "-f", "143.05M"], "choose a transmitter"),
        (["-T", "nowhere"], "available: graves"),
        (["-f", "5M"], "invalid frequency"),
        (["-T", "graves", "--file", "missing"], "missing"),
        (["-f", "91M", "--fm", "--save", "x"], "doesn't fit"),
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


def test_ends_cleanly_when_the_radio_disappears(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class Unplugged(SyntheticSource):
        def generate(self, n: int) -> np.ndarray:
            if self._n > 9 * 256e3:
                raise RuntimeError("RTL-SDR read failed")
            return super().generate(n)

    source = Unplugged(256e3, 143.05e6 - 60e3, [echo_traffic(143.05e6)], noise_dbfs=-42)
    monkeypatch.setattr("radiokit.cli.main.live_source", lambda *a, **k: source)
    saved = tmp_path / "band"
    result = runner.invoke(app, ["meteors", "-T", "graves", "--save", str(saved)])
    assert result.exit_code == 1
    assert "short trail" in result.output
    assert "the radio stopped" in result.output
    assert saved.with_suffix(".sigmf-meta").exists()
