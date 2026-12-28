"""SSTV in the browser interface: live decoding, recordings and the gallery (no browser)."""

from __future__ import annotations

import datetime as dt
import json
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")

from radiokit.dsp.types import ComplexArray
from radiokit.server.config import SourceConfig, SstvSettings
from radiokit.server.engine import Engine
from radiokit.server.gallery import Gallery
from radiokit.server.hub import ClientChannel, Hub
from radiokit.server.protocol import SSTV_HEADER
from radiokit.server.receiver import ReceiverSettings
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.sstv import SstvError, SstvService, StreamOrigin
from radiokit.server.workers import BlockWorker, IqBlock
from radiokit.sinks import SigMFRecorder
from radiokit.sources.synthetic import SstvStation, SyntheticSource
from radiokit.sstv import MODES, color_card, encode_audio
from test_server_engine import Recorder, wait_for
from test_server_web import get, port, request, static, until, ws

__all__ = ["port", "static"]  # fixtures

SAMPLE = Path(__file__).parents[1] / "data" / "samples" / "sstv_robot36_wikipedia.wav"
FS = 96_000
ROBOT36 = MODES["robot36"]
CARD = color_card(ROBOT36)
NOON = dt.datetime(2026, 5, 1, 12, tzinfo=dt.UTC)


@cache
def baseband(seconds: float) -> ComplexArray:
    """The start of a Robot 36 transmission, FM, after half a second of plain carrier."""
    audio = encode_audio(CARD, ROBOT36, FS)[: round(seconds * FS)]
    phase = 2 * np.pi * 3500 / FS * np.cumsum(np.concatenate([np.zeros(FS // 2), audio]))
    return (0.1 * np.exp(1j * phase)).astype(np.complex64)


class SstvRecorder(Recorder):
    """Also remembers what is said about SSTV."""

    def __init__(self) -> None:
        super().__init__()
        self.sstv: list[dict[str, Any]] = []
        self.lines: list[bytes] = []

    def on_sstv(self, state: dict[str, Any]) -> None:
        json.dumps(state)
        self.sstv.append(state)

    def on_sstv_lines(self, frame: bytes) -> None:
        self.lines.append(frame)


@pytest.fixture
def out() -> SstvRecorder:
    return SstvRecorder()


@pytest.fixture
def service(out: SstvRecorder, tmp_path: Path) -> Iterator[SstvService]:
    library = RecordingLibrary(tmp_path)
    s = SstvService(out, library, Gallery(tmp_path / "sstv"))
    s.launch()
    s.configure(SstvSettings(on=True, freq=145.8e6))
    yield s
    s.close()


def feed(
    service: SstvService,
    iq: ComplexArray,
    offset: Callable[[int], float] = lambda i: 0.0,
    skip: range = range(0),
    first_index: int = 0,
) -> None:
    """Send ``iq`` in blocks; ``offset(i)`` is how far from the middle the signal is in block i."""
    size = 4096
    for i in range(iq.size // size):
        if i in skip:
            continue
        x = iq[i * size : (i + 1) * size]
        f = offset(i)
        n = np.arange(i * size, i * size + size)
        x = (x * np.exp(2j * np.pi * f / FS * n)).astype(np.complex64)
        service.offer(IqBlock(x, first_index + i * size, 145.8e6 - f, FS, 1))
        while len(service._worker._queue) > 50:  # decoding is slower than this loop
            time.sleep(0.001)
    service.end()
    service._worker.call(done := threading.Event().set)
    wait_for(lambda: done.__self__.is_set(), 20)  # type: ignore[attr-defined]


def error(rgb: np.ndarray, lines: int) -> float:
    a, b = rgb[:lines].astype(float), CARD[:lines].astype(float)
    return float(np.sqrt(np.mean((a - b) ** 2)))


def picture(service: SstvService) -> tuple[dict[str, Any], np.ndarray]:
    from PIL import Image

    (entry,) = service.gallery.list()
    return entry, np.asarray(Image.open(service.gallery.file(entry["id"])).convert("RGB"))


# -- live ----------------------------------------------------------------------------------------
def test_live_picture_is_drawn_line_by_line_and_saved(
    service: SstvService, out: SstvRecorder
) -> None:
    service.begin(StreamOrigin("flight", index=1000, started=NOON))
    feed(service, baseband(15), first_index=1000 + 10 * FS)
    entry, rgb = picture(service)
    assert entry["mode"] == "Robot 36"
    assert entry["freq"] == 145.8e6
    assert entry["source"] == "flight"
    assert entry["time"].startswith("2026-05-01T12:00:11")  # 10 s + 0.5 s + VIS header
    assert not entry["complete"]
    assert 85 <= entry["lines"] <= 95
    assert error(rgb, int(entry["lines"])) < 25

    # Browsers saw it grow, and can put the same picture together from the lines.
    grown = [s["image"]["lines"] for s in out.sstv if s["image"]]
    assert grown == sorted(grown)
    assert len(set(grown)) > 20
    seen = np.zeros_like(CARD)
    for frame in out.lines:
        kind, version, width, number, first, count = SSTV_HEADER.unpack_from(frame)
        assert (kind, version, width, number) == (3, 1, 320, 1)
        pixels = np.frombuffer(frame, np.uint8, offset=SSTV_HEADER.size)
        seen[first : first + count] = pixels.reshape(count, width, 3)
    # (The saved one is decoded once more, with the line times known from the whole picture.)
    n = int(entry["lines"])
    assert np.abs(seen[:n].astype(float) - rgb[:n]).mean() < 8
    assert out.sstv[-1]["image"] is None
    assert out.sstv[-1]["last"] == entry["id"]


def test_retuning_the_hardware_does_not_disturb_a_picture(service: SstvService) -> None:
    feed(service, baseband(12), offset=lambda i: 12e3 if i > 120 else -15e3)
    entry, rgb = picture(service)
    assert error(rgb, int(entry["lines"])) < 28


def test_lost_samples_cost_only_the_lines_they_were_in(service: SstvService) -> None:
    feed(service, baseband(15), skip=range(150, 165))  # 0.64 s, about 4 lines
    entry, rgb = picture(service)
    good = [*range(30), *range(60, 80)]
    assert entry["lines"] > 80
    assert np.sqrt(np.mean((rgb[good].astype(float) - CARD[good]) ** 2)) < 28


def test_doppler_shift_is_followed(service: SstvService) -> None:
    service.set_shift(3e3)
    x = baseband(8)
    shifted = x * np.exp(2j * np.pi * 3e3 / FS * np.arange(x.size))
    feed(service, shifted.astype(np.complex64))
    entry, rgb = picture(service)
    assert error(rgb, int(entry["lines"])) < 28


def test_switching_off_keeps_the_partial_picture(service: SstvService, out: SstvRecorder) -> None:
    threading.Thread(target=feed, args=(service, baseband(15)), daemon=True).start()
    wait_for(lambda: any(s["image"] and s["image"]["lines"] > 40 for s in list(out.sstv)), 20)
    assert (service.live_png() or b"").startswith(b"\x89PNG")
    service.configure(SstvSettings(on=False))
    wait_for(lambda: len(service.gallery.list()) == 1)
    assert service.live_png() is None


def test_changing_the_frequency_ends_the_picture(service: SstvService, out: SstvRecorder) -> None:
    thread = threading.Thread(target=feed, args=(service, baseband(15)), daemon=True)
    thread.start()
    wait_for(lambda: any(s["image"] and s["image"]["lines"] > 40 for s in list(out.sstv)), 20)
    service.configure(SstvSettings(on=True, freq=145.7e6))
    thread.join(20)
    (entry,) = service.gallery.list()
    assert entry["freq"] == 145.8e6  # where it was received


def test_nothing_is_decoded_while_off(service: SstvService, out: SstvRecorder) -> None:
    service.configure(SstvSettings(on=False))
    feed(service, baseband(8))
    assert out.lines == []
    assert service.gallery.list() == []


def test_a_folder_that_cannot_be_written_is_reported(
    service: SstvService, out: SstvRecorder, tmp_path: Path
) -> None:
    (tmp_path / "sstv").write_text("a file is in the way")
    feed(service, baseband(8))
    assert "could not be saved" in out.sstv[-1]["notice"]


def test_calls_are_not_discarded_when_a_worker_is_behind() -> None:
    gate, done = threading.Event(), []
    worker = BlockWorker("test", lambda block: void(gate.wait(5)), 2)
    worker.start()
    block = IqBlock(np.zeros(4, np.complex64), 0, 0.0, 1.0, 1)
    worker.offer(block)
    worker.call(lambda: done.append("a"))
    for _ in range(10):
        worker.offer(block)
    worker.call(lambda: done.append("b"))
    gate.set()
    wait_for(lambda: done == ["a", "b"])
    worker.stop()


def void(_: object) -> None:
    pass


def test_engine_feeds_the_decoder(out: SstvRecorder, tmp_path: Path) -> None:
    def source(config: SourceConfig) -> SyntheticSource:
        station = SstvStation(145.8e6, mode="robot36")
        return SyntheticSource(
            config.sample_rate, config.center_freq, [station], noise_dbfs=-70, realtime=True
        )

    library = RecordingLibrary(tmp_path)
    sstv = SstvService(out, library, Gallery(tmp_path / "sstv"))
    sstv.configure(SstvSettings(on=True))
    config = SourceConfig(kind="simulated", center_freq=145.6e6, sample_rate=1.024e6)
    receiver = ReceiverSettings(freq=145.5e6, mode="nbfm")  # listening elsewhere
    engine = Engine(out, source, config, receiver, library, sstv)
    engine.launch()
    try:
        engine.start(config).result(5)
        wait_for(lambda: any(s["image"] and s["image"]["lines"] > 8 for s in list(out.sstv)), 10)
        engine.set_center(145.7e6).result(5)
        time.sleep(1)
        engine.stop().result(5)
        wait_for(lambda: len(sstv.gallery.list()) == 1)
    finally:
        engine.close()
    entry, rgb = picture(sstv)
    n = int(entry["lines"])
    errors = np.sqrt(np.mean((rgb[:n].astype(float) - CARD[:n]) ** 2, axis=(1, 2)))
    assert np.sum(errors > 30) <= 4  # a pair of lines during the retune, and the cut-off last pair
    assert entry["source"] == "simulated"
    age = dt.datetime.now(dt.UTC) - dt.datetime.fromisoformat(entry["time"])
    assert dt.timedelta(0) < age < dt.timedelta(seconds=30)


# -- files ---------------------------------------------------------------------------------------
def finished(out: SstvRecorder) -> bool:
    job = out.sstv[-1]["job"]
    return bool(job) and not job["running"]


def test_pictures_are_found_in_wav_files(
    service: SstvService, out: SstvRecorder, tmp_path: Path
) -> None:
    shutil.copy(SAMPLE, tmp_path / "pass_20260501T120000Z.wav")
    service.decode_file("pass_20260501T120000Z.wav")
    with pytest.raises(SstvError, match="being decoded"):
        service.decode_file("pass_20260501T120000Z.wav")
    wait_for(lambda: finished(out), 30)
    assert out.sstv[-1]["job"]["found"] == 1
    entry, _ = picture(service)
    assert entry["complete"]
    assert entry["freq"] is None
    assert entry["source"] == "pass_20260501T120000Z.wav"
    assert entry["time"].startswith("2026-05-01T12:00:0")
    # Searching again replaces the picture.
    service.decode_file("pass_20260501T120000Z.wav")
    wait_for(lambda: finished(out), 30)
    assert len(service.gallery.list()) == 1


def test_pictures_are_found_in_iq_recordings(
    service: SstvService, out: SstvRecorder, tmp_path: Path
) -> None:
    iq = baseband(12)
    shifted = iq * np.exp(2j * np.pi * 20e3 / FS * np.arange(iq.size))
    with SigMFRecorder(tmp_path / "iss", FS, 145.78e6) as rec:
        rec.write(shifted.astype(np.complex64))
    service.decode_file("iss.sigmf-meta")
    wait_for(lambda: finished(out), 30)
    assert out.sstv[-1]["job"]["problem"] is None
    entry, rgb = picture(service)
    assert entry["freq"] == 145.8e6
    assert error(rgb, int(entry["lines"])) < 28


def test_search_can_be_stopped(service: SstvService, out: SstvRecorder, tmp_path: Path) -> None:
    shutil.copy(SAMPLE, tmp_path / "a.wav")
    service.decode_file("a.wav")
    service.cancel_file()
    wait_for(lambda: finished(out), 5)


def test_a_search_can_be_stopped_from_its_first_moment(
    service: SstvService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once others see that it runs, nothing may undo that they stop it."""
    clear = service._jobs._cancel.clear
    running: list[bool] = []

    def watched() -> None:
        running.append(service._jobs._state is not None)  # (its lock may be held)
        clear()

    monkeypatch.setattr(service._jobs._cancel, "clear", watched)
    shutil.copy(SAMPLE, tmp_path / "a.wav")
    service.decode_file("a.wav")
    service.cancel_file()
    assert running == [False]


def test_closing_waits_for_a_search_that_is_just_starting(
    service: SstvService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    start = threading.Thread.start
    closers: list[threading.Thread] = []
    closed: list[bool] = []

    def close() -> None:
        service._jobs.close()
        closed.append(service._jobs.running)

    def closed_meanwhile(thread: threading.Thread) -> None:
        if thread.name.endswith("-file"):
            closers.append(threading.Thread(target=close))
            start(closers[0])
            time.sleep(0.1)
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", closed_meanwhile)
    shutil.copy(SAMPLE, tmp_path / "a.wav")
    service.decode_file("a.wav")
    closers[0].join(10)
    assert closed == [False]


@pytest.mark.parametrize("name", ["missing.wav", "../secret.wav", "broken.wav"])
def test_unusable_recordings_are_refused(service: SstvService, tmp_path: Path, name: str) -> None:
    (tmp_path / "broken.wav").write_bytes(b"RIFF")
    with pytest.raises(SstvError, match="can't be decoded"):
        service.decode_file(name)


def test_a_recording_that_vanishes_is_refused(
    service: SstvService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleted after it was found, by another browser or program."""
    shutil.copy(SAMPLE, tmp_path / "a.wav")

    def gone(recording_id: str) -> None:
        raise FileNotFoundError("this recording no longer exists")

    monkeypatch.setattr(service._library, "started", gone)
    with pytest.raises(SstvError, match="can't be decoded: this recording no longer exists"):
        service.decode_file("a.wav")


# -- over the web --------------------------------------------------------------------------------
def test_gallery_over_http(port: int, tmp_path: Path) -> None:
    assert get(port, "/api/sstv/live")[0] == 404
    (tmp_path / "recordings").mkdir(exist_ok=True)
    shutil.copy(SAMPLE, tmp_path / "recordings" / "a.wav")
    with ws(port) as conn:
        state = until(conn, "sstv")
        assert state["on"] is False
        settings = {"on": True, "freq": 145.9e6, "mode": "robot36"}
        assert request(conn, cmd="sstv", settings=settings)["ok"]
        bad = request(conn, cmd="sstv", settings={**settings, "mode": "scottie1"})
        assert bad["error"]["code"] == "invalid"
        assert not request(conn, cmd="sstv_file", recording="../a.wav")["ok"]
        assert request(conn, cmd="sstv_file", recording="a.wav")["ok"]
        end = time.monotonic() + 30
        while (job := until(conn, "sstv")["job"]) is None or job["running"]:
            assert time.monotonic() < end
    listing = json.loads(get(port, "/api/sstv")[2])
    (entry,) = listing["pictures"]
    status, headers, _ = get(port, f"/api/sstv/pictures/{entry['id']}")
    assert (status, headers["content-type"]) == (200, "image/png")

    (tmp_path / "recordings" / "secret.png").write_bytes(b"x")
    own = {"Origin": f"http://127.0.0.1:{port}"}
    for name in ("..%2Fsecret.png", "%2e%2e%2fsecret.png", "nothing.png"):
        assert get(port, f"/api/sstv/pictures/{name}")[0] == 404
        assert get(port, f"/api/sstv/pictures/{name}", "DELETE", **own)[0] in (404, 405)
    assert (tmp_path / "recordings" / "secret.png").exists()
    evil = {"Origin": "https://evil.example"}
    path = f"/api/sstv/pictures/{entry['id']}"
    assert get(port, path, "DELETE", **evil)[0] == 403
    assert get(port, path, "DELETE", **own)[0] == 204
    assert json.loads(get(port, "/api/sstv")[2])["pictures"] == []


def test_late_browsers_are_told_the_current_state() -> None:
    import asyncio

    async def run() -> list[str | bytes]:
        hub = Hub()
        hub.on_sstv({"type": "sstv", "on": True})
        client = ClientChannel(asyncio.get_running_loop())
        hub.connect(client)
        hub.on_sstv_lines(b"\x03lines")
        return await client.next_messages()

    assert asyncio.run(run()) == ['{"type": "sstv", "on": true}', b"\x03lines"]
