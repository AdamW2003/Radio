"""Recording and playback in the browser interface (no browser)."""

from __future__ import annotations

import hashlib
import json
import threading
import time
import wave
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")

from fake_rtlsdr import FakeRtlSdr
from radiokit.dsp.types import ComplexArray
from radiokit.server import recorder as recorder_module
from radiokit.server.config import SourceConfig, SpectrumSettings
from radiokit.server.engine import Engine, EngineError
from radiokit.server.receiver import ReceiverSettings
from radiokit.server.recorder import Recording
from radiokit.server.recordings import RecordingLibrary, receiver_from_recording
from radiokit.server.workers import IqBlock
from radiokit.sinks import SigMFRecorder, WavSink
from radiokit.sources import FileSource, RtlSdrSource, SyntheticSource, Tone
from radiokit.sources.base import SampleSource, SourceInfo
from radiokit.sources.file import read_recording_info
from test_server_engine import Recorder, peak_freq, wait_for

FS = 1.024e6
SIM = SourceConfig(kind="simulated", center_freq=100e6, sample_rate=FS)
NBFM = ReceiverSettings(freq=100.2e6, mode="nbfm")


def tone_source(config: SourceConfig) -> SampleSource:
    return SyntheticSource(
        config.sample_rate,
        config.center_freq,
        [Tone(100.2e6)],
        noise_dbfs=-60,
        realtime=True,
        emulate_rtlsdr=True,
    )


@pytest.fixture
def out() -> Recorder:
    return Recorder()


@pytest.fixture
def library(tmp_path: Path) -> RecordingLibrary:
    return RecordingLibrary(tmp_path / "recordings", min_free_bytes=0)


@pytest.fixture
def make(out: Recorder, library: RecordingLibrary) -> Iterator[Callable[..., Engine]]:
    engines: list[Engine] = []

    def _make(factory: Callable[[SourceConfig], SampleSource] = tone_source) -> Engine:
        engine = Engine(out, factory, SIM, NBFM, library)
        engine.launch()
        engines.append(engine)
        return engine

    yield _make
    for e in engines:
        e.close()


def recorded(out: Recorder) -> float:
    """Seconds recorded so far."""
    progress = out.stats[-1]["recording"] if out.stats else None
    return float(progress["seconds"]) if progress else 0.0


def record(engine: Engine, out: Recorder, seconds: float = 0.6, **what: bool) -> None:
    """Record for a moment and wait until the files are complete."""
    revision = out.states[-1]["recordings_rev"]
    engine.start_recording(**{"iq": False, "audio": False, **what}).result(5)
    wait_for(lambda: recorded(out) >= seconds)
    engine.stop_recording().result(5)
    assert out.states[-1]["recording"] is None
    wait_for(lambda: out.states[-1]["recordings_rev"] > revision)


def make_iq(folder: Path, name: str = "tone", seconds: float = 1.0, **extra: Any) -> str:
    """A cu8 recording with a tone at 100.2 MHz; returns its id."""
    source = tone_source(SIM)
    with SigMFRecorder(folder / name, FS, 100e6, extra=extra) as sink:
        for _ in range(10):
            sink.write(source.generate(round(seconds * FS / 10)))  # type: ignore[attr-defined]
    return f"{name}.sigmf-meta"


# -- writing files -----------------------------------------------------------------------------
def test_records_iq_and_audio_together(
    make: Callable[..., Engine], out: Recorder, library: RecordingLibrary
) -> None:
    engine = make()
    engine.start(SIM).result(5)
    engine.start_recording(iq=True, audio=True).result(5)
    assert out.states[-1]["recording"] == {"iq": True, "audio": True}
    wait_for(lambda: recorded(out) > 0.7)
    assert library.list() == []  # unfinished files aren't offered
    status = out.stats[-1]["recording"]
    assert status["bytes"] == pytest.approx(status["seconds"] * (2 * FS + 2 * 48000), rel=0.2)
    assert status["free_bytes"] > 0
    assert status["lost_samples"] == 0
    engine.stop_recording().result(5)
    wait_for(lambda: out.states[-1]["recordings_rev"] == 1)
    assert out.states[-1]["recording_problem"] is None

    audio, iq = sorted(library.list(), key=lambda r: r["kind"])
    assert iq["name"] == audio["name"]
    assert iq["name"].startswith("100.2MHz_nbfm_20")
    assert iq["problem"] is None and audio["problem"] is None
    assert iq["center_freq"] == 100e6
    assert audio["seconds"] == pytest.approx(iq["seconds"], abs=0.3)

    files = library.files(iq["id"])
    meta = json.loads(files["meta"].read_text())
    data = files["data"].read_bytes()
    assert meta["global"]["core:datatype"] == "cu8"
    assert meta["global"]["core:sha512"] == hashlib.sha512(data).hexdigest()
    assert receiver_from_recording(library.info(iq["id"])) == NBFM
    assert meta["annotations"] == []
    with wave.open(str(library.files(audio["id"])["audio"])) as w:
        assert (w.getframerate(), w.getnchannels()) == (48000, 1)


class ScriptedSource(SampleSource):
    """Counts up in cu8 steps so that lost or repeated samples are obvious."""

    def __init__(self, blocks: int = 60) -> None:
        super().__init__()
        self.blocks = blocks
        self.go = threading.Event()

    sample_rate = FS  # type: ignore[assignment]
    center_freq = 100e6  # type: ignore[assignment]

    def info(self) -> SourceInfo:
        return SourceInfo(FS, 100e6, native_datatype="cu8")

    def _stream(self, block_size: int) -> Iterator[ComplexArray]:
        n = 0
        for k in range(self.blocks):
            if k == 1:
                self.go.wait(5)
            if k == 40:  # the dongle lost some
                self.stats.record_drop(n, 1000)
            values = (np.arange(n, n + block_size) % 251).astype(np.float32)
            n += block_size
            yield ((values - 127.5) / 127.5).astype(np.complex64)
            time.sleep(0.002)
        self.go.clear()
        self.go.wait(5)


def test_every_sample_is_written_and_gaps_are_marked(
    make: Callable[..., Engine], out: Recorder, library: RecordingLibrary
) -> None:
    source = ScriptedSource()
    engine = make(lambda _: source)
    engine.start(SIM).result(5)
    engine.start_recording(iq=True, audio=False)
    source.go.set()
    wait_for(lambda: not source.go.is_set())
    source.go.set()  # ends the stream, like an unplugged dongle
    wait_for(lambda: out.states[-1]["recordings_rev"] > 0)
    state = out.states[-1]
    assert state["error"]["code"] == "device_lost"
    assert "saved" in state["recording_problem"]["message"]

    (entry,) = library.list()
    files = library.files(entry["id"])
    i = np.frombuffer(files["data"].read_bytes(), np.uint8)[::2].astype(int)
    assert i.size > 50 * 16384
    assert set(np.unique(np.diff(i))) == {1, -250}  # complete and in order
    (gap,) = json.loads(files["meta"].read_text())["annotations"]
    assert gap["radiokit:dropped_samples"] == 1000
    assert (gap["core:sample_start"] - i.size) % 16384 == 0


def test_a_stalled_disk_loses_only_old_samples(
    library: RecordingLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The radio is never held up, memory stays bounded and the gap is documented."""
    release = threading.Event()
    write = SigMFRecorder.write

    def slow_write(self: SigMFRecorder, block: ComplexArray) -> None:
        write(self, block)
        assert release.wait(10)

    monkeypatch.setattr(SigMFRecorder, "write", slow_write)
    monkeypatch.setattr(recorder_module, "_WRITE_INTERVAL_S", 0.01)
    done = threading.Event()
    rec = Recording(library, SourceInfo(FS, 100e6, "cu8"), NBFM, 1000 / FS, iq=True, audio=False,
                    on_done=lambda _: done.set())  # fmt: skip
    rec.start()
    samples = np.zeros(1000, np.complex64)
    limit = rec._blocks.maxlen
    assert limit is not None
    offered = limit + 500
    rec.offer_iq(IqBlock(samples, 0, 100e6, FS, 1))
    wait_for(lambda: rec._sigmf is not None and rec._sigmf.samples_written == 1000)
    t0 = time.monotonic()
    for k in range(1, offered):
        rec.offer_iq(IqBlock(samples, k * 1000, 100e6, FS, 1))
    assert time.monotonic() - t0 < 1
    assert len(rec._blocks) == limit
    release.set()
    rec.finish()
    assert done.wait(10)
    status = rec.status()
    assert status["lost_samples"] == (offered - 1 - limit) * 1000
    assert status["seconds"] * FS + status["lost_samples"] == offered * 1000
    (entry,) = library.list()
    notes = json.loads(library.files(entry["id"])["meta"].read_text())["annotations"]
    assert [n["radiokit:dropped_samples"] for n in notes] == [status["lost_samples"]]


@pytest.mark.parametrize("given_up", [False, True])
def test_the_end_of_a_recording_is_noticed_however_busy_the_engine_is(
    make: Callable[..., Engine], out: Recorder, monkeypatch: pytest.MonkeyPatch, *, given_up: bool
) -> None:
    """Also if nobody waits any more for the commands before it."""
    engine = make()
    engine.start(SIM).result(5)
    engine.start_recording(iq=True, audio=False).result(5)
    recording = engine._recording
    assert recording is not None
    busy, go_on = threading.Event(), threading.Event()
    pump = engine._pump

    def wait(stream: Any) -> None:  # the radio takes its time
        busy.set()
        assert go_on.wait(10)
        pump(stream)

    monkeypatch.setattr(engine, "_pump", wait)
    assert busy.wait(5)
    while not engine._commands.full():
        command = engine._submit(lambda: None)
        assert not given_up or command.cancel()
    recording.finish("The disk is almost full.")  # as it does by itself
    assert recording.join(5)
    go_on.set()
    wait_for(lambda: out.states[-1]["recording"] is None)
    assert out.states[-1]["recording_problem"]["message"] == "The disk is almost full."


def test_blocks_from_before_a_retune_are_left_out(library: RecordingLibrary) -> None:
    rec = Recording(library, SourceInfo(FS, 101e6, "cu8"), NBFM, 1000 / FS, iq=True, audio=False,
                    on_done=lambda _: None)  # fmt: skip
    rec.start()
    for k, center in enumerate([100e6, 100e6, 101e6, 101e6, 101e6]):
        rec.offer_iq(IqBlock(np.zeros(1000, np.complex64), k * 1000, center, FS, 1))
    rec.finish()
    assert rec.join(5)
    (entry,) = library.list()
    info = library.info(entry["id"])
    assert (info.center_freq, info.num_samples, info.annotations) == (101e6, 3000, [])


def test_disk_full_before_and_while_recording(
    make: Callable[..., Engine],
    out: Recorder,
    library: RecordingLibrary,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = make()
    engine.start(SIM).result(5)
    monkeypatch.setattr(library, "free_bytes", lambda: -1)
    engine.start_recording(iq=True, audio=True).result(5)
    wait_for(lambda: out.states[-1]["recording_problem"] is not None)
    assert "not enough free disk space" in out.states[-1]["recording_problem"]["message"]
    assert not library.folder.exists()

    monkeypatch.setattr(library, "free_bytes", lambda: 10)
    engine.start_recording(iq=True, audio=True).result(5)
    assert out.states[-1]["recording_problem"] is None
    time.sleep(0.4)
    monkeypatch.setattr(library, "free_bytes", lambda: -1)
    wait_for(lambda: out.states[-1]["recording_problem"] is not None)
    assert "almost full" in out.states[-1]["recording_problem"]["message"]
    assert out.states[-1]["recording"] is None
    assert out.states[-1]["running"] is True
    assert [r["problem"] for r in library.list()] == [None, None]


def test_a_failing_write_still_completes_the_files(
    make: Callable[..., Engine],
    out: Recorder,
    library: RecordingLibrary,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write = SigMFRecorder.write

    def failing(self: SigMFRecorder, block: ComplexArray) -> None:
        if self.samples_written > 100_000:
            raise OSError(28, "No space left on device")
        write(self, block)

    monkeypatch.setattr(SigMFRecorder, "write", failing)
    engine = make()
    engine.start(SIM).result(5)
    engine.start_recording(iq=True, audio=True).result(5)
    wait_for(lambda: out.states[-1]["recording_problem"] is not None)
    assert out.states[-1]["recording_problem"]["message"].endswith("No space left on device")
    assert [r["problem"] for r in library.list()] == [None, None]
    engine.set_center(100.1e6).result(5)  # unlocked again


def test_unwritable_folder(make: Callable[..., Engine], out: Recorder, tmp_path: Path) -> None:
    (tmp_path / "recordings").write_text("a file is in the way")
    engine = make()
    engine.start(SIM).result(5)
    engine.start_recording(iq=False, audio=True).result(5)
    wait_for(lambda: out.states[-1]["recording_problem"] is not None)
    assert "Recording failed" in out.states[-1]["recording_problem"]["message"]


def test_closing_completes_the_recording(
    make: Callable[..., Engine], out: Recorder, library: RecordingLibrary
) -> None:
    engine = make()
    engine.start(SIM).result(5)
    engine.start_recording(iq=True, audio=True).result(5)
    wait_for(lambda: recorded(out) > 0.3)
    engine.close()
    assert [r["problem"] for r in library.list()] == [None, None]
    (iq,) = [r for r in library.list() if r["kind"] == "iq"]
    assert "core:sha512" in library.info(iq["id"]).global_meta


def test_a_checkpoint_makes_a_cut_off_recording_readable(tmp_path: Path) -> None:
    sink = SigMFRecorder(tmp_path / "x", FS, 100e6)
    sink.checkpoint()  # nothing written yet: must work too
    sink.write(np.zeros(1000, np.complex64))
    sink.checkpoint()
    sink._fh.flush()  # ... and here the power fails
    info = read_recording_info(tmp_path / "x")
    assert info.num_samples == 1000
    assert "core:sha512" not in info.global_meta
    sink.close()
    assert "core:sha512" in read_recording_info(tmp_path / "x").global_meta


# -- locking -----------------------------------------------------------------------------------
def test_hardware_is_locked_while_recording_iq(
    make: Callable[..., Engine], out: Recorder, library: RecordingLibrary
) -> None:
    engine = make()
    engine.start(SIM).result(5)
    engine.start_recording(iq=True, audio=False).result(5)
    for attempt in (
        lambda: engine.set_center(101e6),
        lambda: engine.start(SIM.model_copy(update={"sample_rate": 2.4e6})),
        lambda: engine.set_receiver(NBFM.model_copy(update={"freq": 105e6})),
    ):
        with pytest.raises(EngineError) as e:
            attempt().result(5)
        assert e.value.code == "locked"
    with pytest.raises(EngineError, match="already running"):
        engine.start_recording(iq=False, audio=True).result(5)
    # Listening elsewhere in the band is fine.
    engine.set_receiver(NBFM.model_copy(update={"freq": 100.3e6})).result(5)
    engine.set_spectrum(SpectrumSettings(nfft=1024)).result(5)
    assert out.states[-1]["source"]["center_freq"] == 100e6
    engine.stop_recording().result(5)
    engine.set_center(101e6).result(5)


def test_dongle_settings_are_locked_but_the_bias_tee_can_be_switched(
    make: Callable[..., Engine],
) -> None:
    sdr = FakeRtlSdr(callback_interval_s=0.005)
    engine = make(lambda c: RtlSdrSource(c.center_freq, c.sample_rate, sdr_factory=lambda: sdr))
    engine.start(SourceConfig(kind="rtlsdr", center_freq=100e6, sample_rate=FS)).result(5)
    engine.set_bias_tee(True, confirmed=True).result(5)
    engine.start_recording(iq=True, audio=False).result(5)
    for attempt in (lambda: engine.set_gain(20.7), lambda: engine.set_ppm(3)):
        with pytest.raises(EngineError) as e:
            attempt().result(5)
        assert e.value.code == "locked"
    engine.set_bias_tee(False).result(5)  # cutting the power must always be possible
    assert sdr.bias_tee is False


def test_audio_recording_locks_nothing_and_survives_a_rate_change(
    make: Callable[..., Engine], out: Recorder, library: RecordingLibrary
) -> None:
    engine = make()
    engine.start(SIM).result(5)
    engine.start_recording(iq=False, audio=True).result(5)
    engine.set_center(100.1e6).result(5)
    engine.start(SIM.model_copy(update={"sample_rate": 1.8e6})).result(5)
    assert out.states[-1]["recording"] == {"iq": False, "audio": True}
    engine.stop().result(5)  # ends it
    wait_for(lambda: out.states[-1]["recordings_rev"] == 1)
    assert out.states[-1]["recording_problem"] is None
    assert [r["kind"] for r in library.list()] == ["audio"]


def test_recording_needs_a_running_radio(make: Callable[..., Engine]) -> None:
    with pytest.raises(EngineError, match="Start the radio"):
        make().start_recording(iq=True, audio=False).result(5)


# -- playback ----------------------------------------------------------------------------------
def play(recording: str) -> SourceConfig:
    return SourceConfig(kind="recording", recording=recording)


def test_plays_a_recording_and_returns_to_the_radio(
    make: Callable[..., Engine], out: Recorder, library: RecordingLibrary
) -> None:
    engine = make()
    engine.start(SIM).result(5)
    record(engine, out, iq=True)
    (entry,) = library.list()
    elsewhere = NBFM.model_copy(update={"freq": 100.3e6})
    engine.set_receiver(elsewhere).result(5)

    out.rows.clear()
    engine.start(play(entry["id"])).result(5)
    state = out.states[-1]
    assert state["source"]["center_freq"] == 100e6
    assert state["source"]["sample_rate"] == FS
    assert state["live"]["kind"] == "simulated"
    assert state["receiver"]["freq"] == NBFM.freq  # as it was when recording
    assert state["playback"]["paused"] is False
    wait_for(lambda: len(out.rows) > 5)
    assert peak_freq(out.rows[-1][1]) == pytest.approx(100.2e6, abs=300)

    with pytest.raises(EngineError, match="outside the band"):
        engine.set_receiver(NBFM.model_copy(update={"freq": 105e6})).result(5)
    with pytest.raises(EngineError, match="already a recording"):
        engine.start_recording(iq=True, audio=False).result(5)
    with pytest.raises(EngineError, match="being played"):
        engine.check_deletable(entry["id"]).result(5)

    wait_for(lambda: out.states[-1]["playback"]["paused"])  # the end
    state = out.states[-1]
    assert state["running"] is True and state["error"] is None
    assert state["playback"]["position_s"] == state["playback"]["duration_s"]

    engine.start(SourceConfig(**state["live"])).result(5)
    assert out.states[-1]["receiver"]["freq"] == elsewhere.freq
    assert out.states[-1]["playback"] is None
    engine.check_deletable(entry["id"]).result(5)


def test_pause_seek_and_play_again(
    make: Callable[..., Engine], out: Recorder, library: RecordingLibrary
) -> None:
    name = make_iq(library.folder, seconds=2)
    engine = make()
    engine.start(play(name)).result(5)
    wait_for(lambda: len(out.stats) > 0)
    assert 0.3 < out.stats[-1]["position_s"] < 1.5
    engine.set_playback(paused=True).result(5)
    at = out.states[-1]["playback"]["position_s"]
    rows = len(out.rows)
    time.sleep(0.2)
    assert len(out.rows) <= rows + 1
    engine.set_playback(position_s=1.0).result(5)  # moving doesn't resume
    assert out.states[-1]["playback"] == {"paused": True, "position_s": 1.0, "duration_s": 2.0}
    engine.set_playback(position_s=at).result(5)
    engine.set_playback(paused=False).result(5)
    t0 = time.monotonic()
    wait_for(lambda: out.states[-1]["playback"]["paused"])
    assert time.monotonic() - t0 == pytest.approx(2.0 - at, abs=0.25)  # in real time
    engine.set_playback(paused=False).result(5)
    assert out.states[-1]["playback"]["position_s"] == 0
    engine.set_playback(position_s=99).result(5)
    wait_for(lambda: out.states[-1]["playback"]["paused"])


def test_playback_commands_need_a_recording(make: Callable[..., Engine], out: Recorder) -> None:
    engine = make()
    engine.start(SIM).result(5)
    with pytest.raises(EngineError):
        engine.set_playback(paused=True).result(5)
    with pytest.raises(EngineError) as e:
        engine.start(play("../../etc/passwd")).result(5)
    assert e.value.code == "unplayable"
    assert out.states[-1]["running"] is True  # still receiving


def test_records_the_audio_of_a_recording(
    make: Callable[..., Engine], out: Recorder, library: RecordingLibrary
) -> None:
    name = make_iq(library.folder, seconds=1)
    engine = make()
    engine.start(play(name)).result(5)
    engine.start_recording(iq=False, audio=True).result(5)
    wait_for(lambda: out.states[-1]["recordings_rev"] == 1)  # ends with the recording
    (audio,) = [r for r in library.list() if r["kind"] == "audio"]
    assert audio["seconds"] == pytest.approx(1, abs=0.2)


def test_seeking_a_file_source(tmp_path: Path) -> None:
    make_iq(tmp_path)
    with FileSource(tmp_path / "tone") as source:
        whole = np.concatenate(list(source.stream(10_000)))
        assert source.position_s == 1
        source.seek(0.25)
        assert source.position_s == 0.25
        assert np.array_equal(np.concatenate(list(source.stream(7777))), whole[int(FS / 4) :])
        assert next(source.stream(10)) == pytest.approx(whole[:10])  # a seek counts once


# -- the folder --------------------------------------------------------------------------------
def test_receiver_for_recordings_made_elsewhere() -> None:
    def choose(rate: float, center: float, saved: Any = None) -> tuple[float, str, float]:
        info: Any = SimpleNamespace(
            sample_rate=rate, center_freq=center, global_meta={"radiokit:receiver": saved}
        )
        r = receiver_from_recording(info)
        return r.freq, r.mode, r.bandwidth

    assert choose(2e6, 100e6) == (100e6, "wbfm", 200e3)
    assert choose(48e3, 100e6) == (100e6, "nbfm", 12.5e3)
    assert choose(8e3, 7e6) == (7e6, "nbfm", 8e3)
    usb = ReceiverSettings(freq=7.1e6, mode="usb").model_dump()
    assert choose(1e6, 7e6, usb)[:2] == (7.1e6, "usb")
    assert choose(1e6, 9e6, usb)[:2] == (9e6, "nbfm")  # doesn't fit: ignored
    for junk in ("x", 3, {"freq": "a"}, [1]):
        assert choose(1e6, 7e6, junk)[1] == "nbfm"


def test_list_copes_with_anything_in_the_folder(library: RecordingLibrary) -> None:
    assert library.list() == []
    folder = library.folder
    good = make_iq(folder, "good_20260102T030405Z")
    WavSink(folder / "a.wav", 48000).open()
    (folder / "junk.wav").write_bytes(b"junk")
    (folder / "notes.txt").write_text("not a recording")
    (folder / "sub").mkdir()
    (folder / "dir.wav").mkdir()
    (folder / "link.wav").symlink_to(folder / "junk.wav")
    metas = {
        "no-data": '{"global": {"core:datatype": "cu8", "core:sample_rate": 1e6}}',
        "not-json": "{",
        "a-list": "[]",
        "nan": '{"global": {"core:datatype": "cu8", "core:sample_rate": NaN}}',
        "odd-type": '{"global": {"core:datatype": "ri16", "core:sample_rate": 1e6}}',
        "ghz": '{"global": {"core:datatype": "cu8", "core:sample_rate": 1e6}, '
        '"captures": [{"core:frequency": 2.4e9}]}',
        "outside": '{"global": {"core:datatype": "cu8", "core:sample_rate": 1e6, '
        '"core:dataset": "../secret"}}',
    }
    for name, text in metas.items():
        (folder / f"{name}.sigmf-meta").write_text(text)
        if name not in ("no-data", "outside"):
            (folder / f"{name}.sigmf-data").write_bytes(bytes(1000))
    listed = library.list()
    json.dumps(listed, allow_nan=False)
    by_id = {r["id"]: r for r in listed}
    assert set(by_id) == {good, "a.wav", "junk.wav"} | {f"{n}.sigmf-meta" for n in metas}
    assert by_id[good]["problem"] is None
    assert by_id[good]["started"] == "2026-01-02T03:04:05+00:00"
    assert by_id[good]["seconds"] == pytest.approx(1, abs=0.01)
    assert all(by_id[f"{n}.sigmf-meta"]["problem"] for n in metas)
    for bad in ("../recordings/a.wav", "/etc/passwd", "sub", "notes.txt", "link.wav", "", ".."):
        with pytest.raises(FileNotFoundError):
            library.files(bad)
    library.delete(good)
    assert not list(folder.glob("good*"))


def test_names_never_collide(library: RecordingLibrary) -> None:
    first = library.reserve(NBFM, ["iq", "audio"])
    second = library.reserve(NBFM, ["audio"])
    stems = {p.name.split(".sigmf")[0].removesuffix(".wav") for p in first.values()}
    assert len(stems) == 1
    assert second["audio"].stem not in stems
