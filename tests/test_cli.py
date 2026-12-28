"""End-to-end CLI tests (no hardware: file inputs and --simulate)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import SAMPLES_DIR
from radiokit.cli.main import app
from radiokit.device import hardware_available
from radiokit.sources import read_recording_info

runner = CliRunner()
FM = SAMPLES_DIR / "fm_broadcast_synthetic.sigmf-meta"
OOK = SAMPLES_DIR / "ism433_ook_synthetic.sigmf-meta"


def reported_freqs(text: str) -> list[float]:
    """Frequencies (MHz) listed in a signals table."""
    import re

    return [float(m) for m in re.findall(r"(\d+\.\d+) MHz │", text)]


def run(*args: str) -> str:
    result = runner.invoke(app, list(args), catch_exceptions=False)
    assert result.exit_code == 0, result.output
    return result.output


def test_help_lists_commands() -> None:
    out = run("--help")
    for cmd in ("devices", "info", "record", "play", "listen", "spectrum", "scan", "decode"):
        assert cmd in out


def test_presets() -> None:
    assert "fm_broadcast" in run("presets")


def test_info() -> None:
    out = run("info", str(FM))
    assert "100.1 MHz" in out and "cu8" in out and "0.25 MS/s" in out
    assert "ook_packet" in run("info", str(OOK))


def test_text_from_elsewhere_is_shown_as_it_is(tmp_path: Path) -> None:
    """In square brackets it would be taken for markup, and disappear or be an error. Between colons
    it could become an emoji."""
    folder = tmp_path / "with [red]brackets"
    folder.mkdir()
    for file in FM.parent.glob("fm_broadcast_synthetic.*"):
        shutil.copy(file, folder)
    path = folder / FM.name
    meta = json.loads(path.read_text())
    meta["global"]["core:description"] = "see [/notes] and [red]this :100:"
    meta["annotations"] = [{"core:sample_start": 0, "core:comment": "a [/] b :x:"}]
    path.write_text(json.dumps(meta))

    def shown(text: str, *args: str) -> bool:
        return "".join(text.split()) in "".join(run(*args).split())  # (lines are wrapped)

    for text in ("see [/notes] and [red]this :100:", "a [/] b :x:", str(path)):
        assert shown(text, "info", str(path))
    wav = folder / "out.wav"
    assert shown(str(wav), "play", str(path), "-o", str(wav))
    assert shown(str(path), "decode", "ook", "--file", str(path))


def test_info_missing_file(tmp_path: Path) -> None:
    result = runner.invoke(app, ["info", str(tmp_path / "nope")])
    assert result.exit_code == 1


@pytest.mark.skipif(hardware_available(), reason="a dongle is attached")
def test_devices_without_hardware_fails_cleanly() -> None:
    result = runner.invoke(app, ["devices"])
    assert result.exit_code == 1
    assert "librtlsdr" in result.output or "no RTL-SDR" in result.output


def test_record_simulated(tmp_path: Path) -> None:
    out = tmp_path / "rec"
    text = run(
        "record", "-f", "100.1M", "-r", "1.024M", "-t", "200ms", "--simulate", "-o", str(out),
        "--description", "cli test",
    )  # fmt: skip
    assert "no samples dropped" in text
    info = read_recording_info(out)
    assert info.num_samples == 204_800
    assert info.center_freq == 100.1e6
    assert info.description == "cli test"


def test_record_with_preset_and_cf32(tmp_path: Path) -> None:
    out = tmp_path / "p"
    run("record", "--preset", "ism_433", "-t", "50ms", "--format", "cf32", "--simulate",
        "-o", str(out))  # fmt: skip
    info = read_recording_info(out)
    assert info.datatype == "cf32_le" and info.sample_rate == 1.024e6
    assert info.center_freq == 433.92e6


def test_record_raw(tmp_path: Path) -> None:
    run("record", "-f", "433.92M", "-r", "250k", "-t", "100ms", "--raw", "--simulate",
        "-o", str(tmp_path / "r"))  # fmt: skip
    assert (tmp_path / "r.cu8").stat().st_size == 2 * 25_000


@pytest.mark.parametrize(
    "args",
    [
        ["record", "--simulate", "-t", "1s"],  # no frequency
        ["record", "--simulate", "-f", "100M", "-r", "500k"],  # invalid rate
        ["record", "--simulate", "-f", "abc"],  # bad frequency
        ["record", "--simulate", "--preset", "nope"],
    ],
)
def test_record_rejects_bad_input(args: list[str]) -> None:
    result = runner.invoke(app, args)
    assert result.exit_code == 1
    assert "error" in result.output


def _wav_tone(path: Path) -> tuple[int, float, int]:
    import wave

    import numpy as np

    from helpers import dominant_freq

    with wave.open(str(path)) as w:
        fs = w.getframerate()
        a = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(np.float32) / 32767
    return fs, dominant_freq(a[a.size // 4 :], fs), a.size


def test_play_fm_sample_to_wav(tmp_path: Path) -> None:
    out = tmp_path / "fm.wav"
    run("play", str(FM), "--demod", "wbfm", "-o", str(out))
    fs, f, n = _wav_tone(out)
    assert fs == 48_000 and n == pytest.approx(0.4 * 48_000, abs=10)
    assert f == pytest.approx(1000, abs=5)


def test_play_start_and_duration(tmp_path: Path) -> None:
    out = tmp_path / "part.wav"
    run("play", str(FM), "-o", str(out), "--start", "100ms", "--duration", "200ms")
    assert _wav_tone(out)[2] == pytest.approx(0.2 * 48_000, abs=10)


@pytest.mark.parametrize(
    ("args", "tones"),
    [
        (["--preset", "fm_broadcast", "-f", "104.3M"], (349.2, 440.0, 523.3)),  # a chord
        (["--preset", "airband"], (800.0,)),
        (["-f", "7.099M", "--direct-sampling", "2", "-r", "1.024M", "--demod", "usb"], (1000.0,)),
        (["--preset", "ham_2m_nbfm"], (1000.0,)),
    ],
)
def test_listen_simulated(tmp_path: Path, args: list[str], tones: tuple[float, ...]) -> None:
    out = tmp_path / "live.wav"
    run("listen", *args, "--simulate", "-t", "600ms", "-o", str(out))
    _, f, _ = _wav_tone(out)
    assert min(abs(f - t) for t in tones) < 10


def test_spectrum_from_file(tmp_path: Path) -> None:
    out = tmp_path / "s.png"
    text = run("spectrum", "--file", str(OOK), "--nfft", "256", "-o", str(out))
    assert "433.9698 MHz" in text or "433.97" in text
    assert out.stat().st_size > 10_000


def test_spectrum_simulated(tmp_path: Path) -> None:
    out = tmp_path / "s.png"
    text = run("spectrum", "-f", "100M", "--simulate", "-t", "200ms", "-o", str(out))
    assert "clipped" in text
    assert any(abs(f - 100.1) < 0.03 for f in reported_freqs(text))


def test_scan_simulated(tmp_path: Path) -> None:
    csv = tmp_path / "scan.csv"
    text = run("scan", "--start", "98M", "--stop", "102M", "--simulate", "--csv", str(csv),
               "--plot", str(tmp_path / "scan.png"), "--averages", "8")  # fmt: skip
    found = reported_freqs(text)
    assert any(abs(f - 99.5) < 0.03 for f in found) and any(abs(f - 100.1) < 0.03 for f in found)
    rows = csv.read_text().strip().splitlines()
    assert rows[0].startswith("center_hz") and len(rows) == 3


def test_decoders_listed() -> None:
    assert "ook" in run("decoders")


def test_decode_file() -> None:
    text = run("decode", "ook", "--file", str(OOK))
    assert text.count("0xb38f0a") == 3 and "3 detection(s)" in text


def test_decode_json_and_options() -> None:
    import json

    lines = run("decode", "ook", "--file", str(OOK), "--json", "-O", "min_pulses=30").splitlines()
    assert lines == []  # 24-pulse packets are below min_pulses=30
    lines = run("decode", "ook", "--file", str(OOK), "--json").strip().splitlines()
    assert [json.loads(line)["fields"]["hex"] for line in lines] == [["b38f0a"]] * 3


def test_decode_simulated_with_default_preset() -> None:
    text = run("decode", "ook", "--simulate", "-t", "600ms")
    assert "0xb38f0a" in text


def test_decode_bad_inputs() -> None:
    assert runner.invoke(app, ["decode", "nope", "--file", str(OOK)]).exit_code == 1
    result = runner.invoke(app, ["decode", "ook", "--file", str(OOK), "-O", "bogus=1"])
    assert result.exit_code == 1 and "cannot create decoder" in result.output


def test_invalid_user_preset_file_is_a_clean_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = tmp_path / "presets.toml"
    bad.write_text("[broken]\n")
    monkeypatch.setenv("RADIOKIT_PRESETS", str(bad))
    result = runner.invoke(app, ["presets"])
    assert result.exit_code == 1
    assert "invalid preset [broken]" in result.output  # brackets not eaten as markup
    assert "Traceback" not in result.output
