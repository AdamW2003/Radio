"""The browser interface's engine with a real RTL-SDR (``make test-hardware``).

An FM broadcast station has to be receivable for the tests that compare frequencies; they are
skipped otherwise. The bias tee is never switched on here: it could damage what is connected.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")

from radiokit.server.config import SourceConfig
from radiokit.server.engine import Engine, EngineError
from radiokit.server.receiver import ReceiverSettings
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.scan import ScanService
from radiokit.server.scanplan import BANDS
from radiokit.server.ships import ShipService
from radiokit.sources.file import read_recording_info
from radiokit.sources.rtlsdr import RtlSdrSource
from test_server_engine import Recorder, decode, wait_for
from test_server_scan import ScanRecorder
from test_server_ships import ShipRecorder

pytestmark = pytest.mark.hardware

RATE = 2.4e6
CONFIG = SourceConfig(kind="rtlsdr", center_freq=100e6, sample_rate=RATE, gain=20)
RECEIVER = ReceiverSettings(freq=100.25e6, mode="wbfm")


@pytest.fixture
def out() -> Recorder:
    return Recorder()


@pytest.fixture
def engine(out: Recorder, tmp_path: Path) -> Iterator[Engine]:
    e = Engine(out, library=RecordingLibrary(tmp_path / "recordings"))
    e.launch()
    e.start(CONFIG, RECEIVER).result(15)
    wait_for(lambda: len(out.rows) > 5)
    yield e
    e.close()


def healthy(out: Recorder) -> None:
    """The dongle delivers in real time and nothing has been lost."""
    assert out.states[-1]["error"] is None
    assert out.states[-1]["running"]
    before = len(out.rows)
    time.sleep(1)
    assert len(out.rows) - before >= 25
    assert out.stats[-1]["dropped_samples"] == 0
    assert out.stats[-1]["behind_s"] < 0.5


def strongest(out: Recorder, seconds: float = 1.0) -> tuple[float, float]:
    """Frequency (Hz) and level above the median (dB) of the strongest 200 kHz of the band."""
    start = len(out.rows)
    time.sleep(seconds)
    rows = [decode(frame) for _, frame in out.rows[start:]]
    info = rows[-1][0]
    power = np.mean([10 ** (levels / 10) for i, levels in rows if i["center"] == info["center"]], 0)
    width = round(200e3 / RATE * power.size)
    smooth = np.convolve(power, np.ones(width) / width, "same")
    edge = power.size // 10
    k = edge + int(np.argmax(smooth[edge:-edge]))
    level = 10 * np.log10(smooth[k] / np.median(smooth))
    return info["center"] + (k / power.size - 0.5) * RATE, float(level)


@pytest.fixture
def station(engine: Engine, out: Recorder) -> float:
    """Frequency of a strong station."""
    for center in (90e6, 93e6, 96e6, 99e6, 102e6, 105e6):
        engine.set_center(center).result(10)
        time.sleep(0.5)
        freq, level = strongest(out)
        if level > 12:
            return freq
    pytest.skip("no strong FM station: check the antenna, or raise the gain in CONFIG")


def test_twenty_seconds_without_a_lost_sample(engine: Engine, out: Recorder) -> None:
    time.sleep(20)
    healthy(out)
    assert out.stats[-1]["uptime_s"] > 19
    assert out.audio


def test_recording_is_complete(engine: Engine, out: Recorder) -> None:
    engine.start_recording(iq=True, audio=True).result(5)
    time.sleep(10)
    engine.stop_recording().result(5)
    wait_for(lambda: len(engine.library.list()) == 2)
    assert out.states[-1]["recording_problem"] is None
    entry = next(r for r in engine.library.list() if r["kind"] == "iq")
    info = read_recording_info(engine.library.files(entry["id"])["meta"])
    assert info.num_samples / RATE == pytest.approx(10, abs=0.5)
    assert "dropped" not in engine.library.files(entry["id"])["meta"].read_text()
    healthy(out)


def test_gain_and_correction_change_while_receiving(engine: Engine, out: Recorder) -> None:
    gains = out.states[-1]["tuner"]["gains_db"]
    assert len(gains) > 5
    for gain in (*gains[:: len(gains) // 4], "auto", 20):
        engine.set_gain(gain).result(5)
    assert out.states[-1]["tuner"]["gain_db"] == pytest.approx(20, abs=2)
    for ppm in (30, -30, 0):
        engine.set_ppm(ppm).result(5)
        assert out.states[-1]["source"]["ppm"] == ppm
    healthy(out)


def test_more_gain_gives_a_stronger_signal(engine: Engine, out: Recorder, station: float) -> None:
    def level(gain: float) -> float:
        engine.set_gain(gain).result(5)
        time.sleep(0.5)
        start = len(out.rows)
        time.sleep(0.5)
        return float(np.mean([decode(frame)[1].mean() for _, frame in out.rows[start:]]))

    assert level(30) > level(0) + 5


def test_a_station_stays_in_place_when_the_hardware_moves(
    engine: Engine, out: Recorder, station: float
) -> None:
    """Rows are labelled with the frequency they were received at, also right after retuning.

    If this fails, look at how `RtlSdrSource` decides which blocks were acquired before `tune`.
    """
    start = len(out.rows)
    for offset in (-600e3, 500e3, -400e3, 700e3):
        engine.set_center(station + offset).result(5)
        time.sleep(0.6)
    wrong = 0
    rows = [decode(frame) for _, frame in out.rows[start:]]
    for info, levels in rows:
        if abs(info["center"] - station) > RATE / 2 - 200e3:
            continue
        freqs = info["center"] + (np.arange(levels.size) / levels.size - 0.5) * RATE
        power = 10 ** (levels / 10)
        here = power[np.abs(freqs - station) < 100e3].mean()
        wrong += here < 4 * np.median(power)
    # The tuner needs a few milliseconds to settle, which may spoil a row per change.
    assert wrong <= 8, f"{wrong} of {len(rows)} rows don't show the station where it is"
    healthy(out)


def test_restarting_and_changing_the_rate(engine: Engine, out: Recorder) -> None:
    for rate in (1.024e6, 2.048e6, 0.25e6, RATE):
        engine.start(CONFIG.model_copy(update={"sample_rate": rate})).result(15)
        time.sleep(0.5)
        assert out.states[-1]["source"]["sample_rate"] == rate
    for _ in range(3):
        engine.stop().result(10)
        engine.start(CONFIG).result(15)
    wait_for(lambda: out.stats[-1]["rows_per_s"] is not None)
    healthy(out)


def test_a_refused_setting_does_not_stop_reception(engine: Engine, out: Recorder) -> None:
    """This once hung for good; see `RtlSdrSource.open`."""

    def impossible(source: object) -> None:
        assert isinstance(source, RtlSdrSource)
        source._sdr.set_sample_rate(100_000)  # below what the RTL2832U can do

    with pytest.raises(EngineError, match="refused"):
        engine._submit(lambda: engine._adjust(impossible)).result(15)
    time.sleep(1)
    healthy(out)


def test_scanning_and_back(tmp_path: Path) -> None:
    out = ScanRecorder()
    service = ScanService(out)
    engine = Engine(out, library=RecordingLibrary(tmp_path / "recordings"), scanner=service)
    engine.launch()
    try:
        engine.start(CONFIG, RECEIVER).result(15)
        engine.start_scanning(BANDS["airband"], 10).result(15)
        wait_for(lambda: service.state()["looks"] >= 5, 15)
        state = service.state()
        assert state["revisit_s"] < 2
        assert state["problem"] is None
        assert None not in state["spectrum"]["level"]
        assert out.stats[-1]["dropped_samples"] == 0
        assert out.states[-1]["tuner"]["bias_tee"] is False
        engine.stop_scanning().result(15)
        source = out.states[-1]["source"]
        assert (source["center_freq"], source["gain"]) == (CONFIG.center_freq, CONFIG.gain)
        wait_for(lambda: len(out.rows) > 5)
        healthy(out)
    finally:
        engine.close()


def test_tracking_ships_and_back(tmp_path: Path) -> None:
    """Only that the dongle does what it is asked to. There may be no water nearby."""
    out = ShipRecorder()
    engine = Engine(out, library=RecordingLibrary(tmp_path / "recordings"), ships=ShipService(out))
    engine.launch()
    try:
        engine.start(CONFIG, RECEIVER).result(15)
        engine.start_tracking("ships").result(15)
        wait_for(lambda: out.ships[-1]["status"] == "live")
        source = out.states[-1]["source"]
        assert (source["center_freq"], source["sample_rate"]) == (162e6, 288e3)
        assert out.states[-1]["tuner"]["bias_tee"] is False
        healthy(out)
        engine.stop_tracking("ships").result(15)
        assert out.states[-1]["source"]["center_freq"] == CONFIG.center_freq
        healthy(out)
    finally:
        engine.close()


def test_the_dongle_is_free_after_closing(out: Recorder, tmp_path: Path) -> None:
    for _ in range(3):
        engine = Engine(out, library=RecordingLibrary(tmp_path))
        engine.launch()
        engine.start(CONFIG, RECEIVER).result(15)
        time.sleep(0.3)
        engine.close()
