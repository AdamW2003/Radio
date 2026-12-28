"""Weather images: running SatDump (a stand-in), the gallery, and what browsers are told."""

from __future__ import annotations

import datetime as dt
import json
import struct
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")
pytest.importorskip("skyfield", reason="needs the 'ui' extra")

from skyfield.api import EarthSatellite

import fake_satdump
import meteor_scene
from radiokit.server import cbor, satdump
from radiokit.server.meteor import MeteorError, MeteorGallery, MeteorService
from radiokit.server.orbit import Orbit
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.swath import Geometry, SwathError
from test_server_passes import METEOR_4, SECOND
from test_server_web import get, port, request, static, until, ws

__all__ = ["port", "static"]  # fixtures

NAME = "meteor-m2-4_137.9MHz_20261225T085441Z"
RECORDING = f"{NAME}.sigmf-meta"


def record(folder: Path, name: str = NAME, **changes: Any) -> None:
    """A recording of a pass, as radiokit makes it. (What is in it doesn't matter here.)"""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.sigmf-data").write_bytes(bytes(20_000))
    received = {
        "satellite": "meteor-m2-4",
        "name": "Meteor-M N2-4",
        "catalog_number": 59051,
        "downlink": "lrpt-137.9",
        "type": "lrpt",
        "freq": 137.9e6,
        "bandwidth_hz": 150e3,
        "time": "2026-12-25T08:55:00Z",
    }
    details = {
        "core:datatype": "cu8",
        "core:sample_rate": 1.024e6,
        "core:version": "1.0.0",
        "radiokit:pass": received,
        "radiokit:orbit": METEOR_4,
        "radiokit:best_snr_db": 11.3,
        **changes,
    }
    capture = {
        "core:sample_start": 0,
        "core:frequency": 138.15e6,
        "core:datetime": "2026-12-25T08:54:41Z",
    }
    meta = {"global": details, "captures": [capture], "annotations": []}
    (folder / f"{name}.sigmf-meta").write_text(json.dumps(meta))


class Browser:
    """Keeps what browsers are told."""

    def __init__(self) -> None:
        self.states: list[dict[str, Any]] = []

    def on_meteor(self, state: dict[str, Any]) -> None:
        self.states.append(state)


class Setup:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.library = RecordingLibrary(folder / "recordings", min_free_bytes=0)
        self.gallery = MeteorGallery(self.library.folder / "meteor")
        self.browser = Browser()
        self.program: str | None = None
        self.service = MeteorService(
            self.browser, self.library, self.gallery, find=lambda: self.program, limit_s=20
        )

    def install(self, **behavior: Any) -> None:
        self.program = fake_satdump.install(self.folder / "bin", **behavior)

    def finish(self) -> dict[str, Any]:
        end = time.monotonic() + 30
        while self.browser.states[-1]["job"]["running"]:
            assert time.monotonic() < end
            time.sleep(0.01)
        job: dict[str, Any] = self.browser.states[-1]["job"]
        return job

    def decode(self, name: str = RECORDING) -> dict[str, Any]:
        self.service.decode(name)
        return self.finish()

    @property
    def runs(self) -> list[dict[str, Any]]:
        assert self.program
        return [c for c in fake_satdump.calls(self.program) if "baseband" in c["args"]]

    def leftovers(self) -> list[Path]:
        return list(self.gallery.folder.glob(".*"))


@pytest.fixture
def setup(tmp_path: Path) -> Iterator[Setup]:
    s = Setup(tmp_path)
    record(s.library.folder)
    yield s
    s.service.close()


# -- running SatDump -----------------------------------------------------------------------------
@pytest.mark.parametrize("version", [1, 2])
def test_images_are_made_and_kept_with_what_belongs_to_them(setup: Setup, version: int) -> None:
    setup.install(version=version)
    job = setup.decode()
    assert (job["found"], job["problem"], job["rate"], job["snr_db"]) == (NAME, None, 72, 11.3)
    (entry,) = setup.gallery.list()
    assert entry["id"] == NAME
    assert (entry["satellite"], entry["name"]) == ("meteor-m2-4", "Meteor-M N2-4")
    assert entry["time"] == "2026-12-25T08:55:00Z"
    assert (entry["freq"], entry["rate"], entry["snr_db"]) == (137.9e6, 72, 11.3)
    assert entry["missing"] == pytest.approx(1 / 40)
    assert [(i["file"], i["channel"]) for i in entry["images"]] == [
        ("channel-1.png", 1),
        ("channel-2.png", 2),
        ("channel-4.png", 4),
        ("avhrr-221-false-color.png", None),
    ]
    assert entry["images"][3]["label"] == "AVHRR 221 False Color"
    assert {(i["width"], i["height"]) for i in entry["images"]} == {(1568, 320)}
    info = setup.gallery.info(NAME)
    assert info.orbit == METEOR_4
    for image in info.images:
        assert image.times is not None
        assert len(image.times) == 40
        assert image.times[3] is None
        assert image.times[4] == pytest.approx(image.times[0] + 4 * fake_satdump.STRIP_S)
    for name in ("channel-1.png", "preview.jpg"):
        assert setup.gallery.file(NAME, name).stat().st_size > 1000
    assert setup.leftovers() == []  # SatDump's other files are large
    assert setup.browser.states[-1]["gallery_rev"] == 1


@pytest.mark.parametrize("version", [1, 2])
def test_how_satdump_is_called(setup: Setup, version: int) -> None:
    setup.install(version=version)
    setup.decode()
    (call,) = setup.runs
    args = call["args"]
    source = str(setup.library.folder / f"{NAME}.sigmf-data")
    if version == 1:
        assert args[:3] == ["meteor_m2-x_lrpt", "baseband", source]
        options = dict(zip(args[4::2], args[5::2], strict=True))
        assert options.pop("--tle_override").endswith("/orbit.txt")
    else:
        assert args[:4] == ["pipeline", "meteor_m2-x_lrpt", "baseband", source]
        options = dict(a.split("=", 1) for a in args[5:])
    # The signal is 250 kHz below the middle, so it has to be moved up.
    assert options == {
        "--samplerate": "1024000",
        "--baseband_format": "cu8",
        "--freq_shift": "250000",
    }


def test_satdump_gets_no_location_no_settings_and_no_network(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QTH", "51.4779 0.0")
    setup.install()
    setup.decode()
    work = setup.gallery.folder / ".work-"
    for call in fake_satdump.calls(setup.program or ""):
        env = call["env"]
        assert "QTH" not in env
        assert env["HOME"].startswith(str(work))
        assert call["cwd"].startswith(str(work))
        assert "qth" not in " ".join(call["args"])
        for name in ("http_proxy", "https_proxy", "HTTPS_PROXY", "all_proxy"):
            assert env[name] == "http://127.0.0.1:9"


def test_the_other_symbol_rate_is_tried_if_the_first_brings_nothing(setup: Setup) -> None:
    setup.install(rate=80)
    assert setup.decode()["rate"] == 80
    assert [r["args"][0] for r in setup.runs] == ["meteor_m2-x_lrpt", "meteor_m2-x_lrpt_80k"]
    assert setup.gallery.info(NAME).rate == 80


def test_no_image_is_a_normal_result(setup: Setup) -> None:
    setup.install(result="nothing")
    job = setup.decode()
    assert (job["found"], job["problem"], job["cancelled"]) == (None, None, False)
    assert job["snr_db"] == 11.3
    assert len(setup.runs) == 2
    assert setup.gallery.list() == []
    assert setup.leftovers() == []
    assert setup.browser.states[-1]["gallery_rev"] == 0


def test_a_second_try_without_result_keeps_the_images_of_the_first(setup: Setup) -> None:
    setup.install()
    setup.decode()
    setup.install(result="nothing")
    setup.decode()
    assert len(setup.gallery.list()) == 1
    setup.install(strips=30)
    setup.decode()
    (entry,) = setup.gallery.list()  # replaced, not added
    assert entry["images"][0]["height"] == 240


def test_images_made_before_a_failure_are_kept(setup: Setup) -> None:
    setup.install(result="fail")
    job = setup.decode()
    assert (job["found"], job["problem"]) == (NAME, None)


def test_a_missing_pipeline_is_a_problem_and_not_a_bad_recording(setup: Setup) -> None:
    setup.install(result="no pipeline")
    assert "meteor_m2-x_lrpt does not exist" in setup.decode()["problem"]
    assert setup.leftovers() == []


def test_it_can_be_stopped(setup: Setup) -> None:
    setup.install(result="hang")
    setup.service.decode(RECORDING)
    end = time.monotonic() + 10
    while setup.browser.states[-1]["job"]["progress"] < 1:
        assert time.monotonic() < end
        time.sleep(0.01)
    assert setup.browser.states[-1]["job"]["step"] == "demodulating"
    assert setup.service.busy_with(RECORDING)
    with pytest.raises(MeteorError, match="Another recording"):
        setup.service.decode(RECORDING)
    setup.service.cancel()
    job = setup.finish()
    assert (job["cancelled"], job["found"], job["problem"]) == (True, None, None)
    assert not setup.service.busy_with(RECORDING)
    assert setup.leftovers() == []


def test_it_can_be_stopped_from_its_first_moment(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once others see that it runs, nothing may undo that they stop it."""
    setup.install()
    clear = setup.service._cancel.clear
    running: list[bool] = []

    def watched() -> None:
        running.append(setup.service._job is not None)  # (its lock may be held)
        clear()

    monkeypatch.setattr(setup.service._cancel, "clear", watched)
    setup.decode()
    assert running == [False]


def test_closing_waits_for_a_job_that_is_just_starting(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup.install()
    start = threading.Thread.start
    closers: list[threading.Thread] = []
    closed: list[bool] = []

    def close() -> None:
        setup.service.close()
        closed.append(setup.service.busy_with(RECORDING))

    def closed_meanwhile(thread: threading.Thread) -> None:
        if thread.name == "radiokit-meteor":
            closers.append(threading.Thread(target=close))
            start(closers[0])
            time.sleep(0.1)
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", closed_meanwhile)
    setup.service.decode(RECORDING)
    closers[0].join(20)
    assert closed == [False]


def test_it_does_not_run_forever(tmp_path: Path) -> None:
    program = fake_satdump.install(tmp_path / "bin", result="hang")
    (tmp_path / "in").write_bytes(b"")
    args = [program, "meteor_m2-x_lrpt", "baseband", str(tmp_path / "in"), str(tmp_path / "out")]
    begin = time.monotonic()
    with pytest.raises(satdump.SatDumpError, match="stopped after"):
        satdump.run([*args, "--samplerate", "1"], tmp_path, limit_s=0.5, cancel=threading.Event())
    assert time.monotonic() - begin < 10


def test_an_unfamiliar_program_is_refused(setup: Setup) -> None:
    program = setup.folder / "satdump"
    program.write_text("#!/bin/sh\necho hello\n")
    program.chmod(0o755)
    setup.program = str(program)
    assert "not supported" in setup.decode()["problem"]
    program.write_text("not a program")
    assert "could not be started" in setup.decode()["problem"]


# -- what can be decoded -------------------------------------------------------------------------
def test_without_satdump_everything_else_works(setup: Setup) -> None:
    setup.service.launch()
    assert setup.browser.states[-1]["satdump"] is False
    with pytest.raises(MeteorError, match="not installed"):
        setup.service.decode(RECORDING)
    setup.install()
    assert setup.service.look()
    assert setup.browser.states[-1]["satdump"] is True


def test_unusable_recordings_are_refused(setup: Setup) -> None:
    setup.install()
    folder = setup.library.folder
    record(folder, "fm", **{"radiokit:pass": None, "core:sample_rate": 100e3})
    (folder / "sound.wav").write_bytes(b"RIFF")
    for name in ("nothing.sigmf-meta", "../x.sigmf-meta", "fm.sigmf-meta", "sound.wav"):
        with pytest.raises(MeteorError, match="can't be decoded"):
            setup.service.decode(name)


def test_a_recording_made_by_hand_has_no_orbit(setup: Setup) -> None:
    setup.install(satellite="Unknown Meteor")
    record(setup.library.folder, "by-hand", **{"radiokit:pass": None})
    setup.decode("by-hand.sigmf-meta")
    info = setup.gallery.info("by-hand")
    assert (info.satellite, info.name, info.orbit) == (None, "Meteor-M", None)
    assert info.time == dt.datetime(2026, 12, 25, 8, 54, 41, tzinfo=dt.UTC)
    assert not info.northbound


def test_the_satellite_that_sent_them_counts_not_the_planned_one(setup: Setup) -> None:
    setup.install(satellite="METEOR-M2-3")
    setup.decode()
    info = setup.gallery.info(NAME)
    assert (info.satellite, info.name) == ("meteor-m2-3", "Meteor-M N2-3")
    assert info.orbit is None  # that was the other one's


def test_the_orbit_in_the_older_form_is_the_same() -> None:
    orbit = Orbit.parse(METEOR_4, 59051)
    name, one, two = orbit.tle().splitlines()
    assert (name, len(one), len(two)) == ("SATELLITE 59051", 69, 69)
    again = EarthSatellite(one, two)
    when = orbit.satellite.epoch + 0.5
    difference = again.at(when).position.km - orbit.satellite.at(when).position.km
    assert np.linalg.norm(difference) < 0.1


# -- on the map ----------------------------------------------------------------------------------
def test_images_find_their_place(setup: Setup) -> None:
    setup.install(strips=130)
    setup.decode()
    assert all(i["on_map"] for i in setup.gallery.list()[0]["images"])
    assert setup.gallery.info(NAME).geometry == Geometry()
    swath = setup.service.place(NAME, "avhrr-221-false-color.png")
    assert abs(swath.time(4) - dt.datetime(2026, 12, 25, 8, 56, tzinfo=dt.UTC)) < SECOND / 100
    with pytest.raises(FileNotFoundError):
        setup.service.place(NAME, "channel-6.png")


def test_images_without_an_orbit_or_with_a_wrong_clock_have_no_place(setup: Setup) -> None:
    setup.install(satellite="METEOR-M2-3")  # not the one whose orbit is stored
    setup.decode()
    assert not any(i["on_map"] for i in setup.gallery.list()[0]["images"])
    with pytest.raises(SwathError, match="Too little is known"):
        setup.service.place(NAME, "channel-1.png")
    setup.install(start="2026-12-25T11:56:00+00:00")
    setup.decode()
    with pytest.raises(SwathError, match="clock"):
        setup.service.place(NAME, "channel-1.png")


def test_images_of_the_previous_version_are_still_read(setup: Setup) -> None:
    setup.install()
    setup.decode()
    stored = setup.gallery.folder / NAME / "pass.json"
    content = json.loads(stored.read_text())
    del content["geometry"]
    stored.write_text(json.dumps(content))
    assert setup.gallery.info(NAME).geometry is None
    assert setup.service.place(NAME, "channel-1.png").geometry == Geometry()


# -- files from another program ------------------------------------------------------------------
def test_cbor() -> None:
    value = {"a": [0, 23, 24, 255, 256, 70_000, 2**40, -1, -500], "b": {"c": None, "d": [True]}}
    value |= {"e": 1.5, "f": 1798189000.123, "g": "µ" * 30, "h": False}
    data = fake_satdump.to_cbor(value)
    assert cbor.loads(data) == value
    for end in range(len(data)):
        with pytest.raises(ValueError, match="ends too early"):
            cbor.loads(data[:end])
    huge = b"\x9b" + struct.pack(">Q", 2**60)  # claims to be a list of 10^18 items
    for bad in (huge, b"\x81" * 100_000, b"\x9f\x01\xff", b"\xc1\x00", b"\xf8\x20"):
        with pytest.raises(ValueError):
            cbor.loads(bad)


def test_damaged_results_are_no_images(tmp_path: Path) -> None:
    folder = tmp_path / "MSU-MR"
    assert satdump.read_images(tmp_path).images == ()
    folder.mkdir()
    (folder / "MSU-MR-1.png").write_bytes(b"\x89PNG not really")
    outside = tmp_path / "secret.png"
    outside.write_bytes(b"x")
    entries = [
        {"file": "MSU-MR-1.png", "name": "1", "timestamps": "yesterday"},
        {"file": "../secret.png", "name": "2"},
        {"file": None},
        7,
    ]
    for content in ({"images": entries}, {"images": 5}, [1], None):
        (folder / "product.cbor").write_bytes(fake_satdump.to_cbor(content))
        assert satdump.read_images(tmp_path).images == ()


# -- the gallery ---------------------------------------------------------------------------------
def test_only_its_own_files_are_deleted(setup: Setup) -> None:
    setup.install()
    setup.decode()
    place = setup.gallery.folder / NAME
    (place / "notes.txt").write_text("mine")
    setup.gallery.delete(NAME)
    assert [p.name for p in place.iterdir()] == ["notes.txt"]
    assert setup.gallery.list() == []


def test_what_a_crash_left_behind_is_removed_later(setup: Setup) -> None:
    left = setup.gallery.workspace()
    (left / "large.soft").write_bytes(b"x")
    setup.gallery.clean(older_than_s=60)
    assert left.exists()  # (perhaps another radiokit is working there)
    setup.gallery.clean(older_than_s=-1)
    assert not left.exists()


def test_over_http(port: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "recordings"
    record(folder)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"), prepend=":")
    own = {"Origin": f"http://127.0.0.1:{port}"}
    with ws(port) as conn:
        assert until(conn, "meteor")["job"] is None
        fake_satdump.install(tmp_path / "bin", result="hang")
        assert request(conn, cmd="meteor", recording=RECORDING)["ok"]
        assert not request(conn, cmd="meteor", recording=RECORDING)["ok"]
        path = f"/api/recordings/{RECORDING}"
        assert get(port, path, "DELETE", **own)[0] == 409  # it is being read
        assert request(conn, cmd="meteor_cancel")["ok"]
        while until(conn, "meteor")["job"]["running"]:
            pass
        fake_satdump.install(tmp_path / "bin")
        assert request(conn, cmd="meteor", recording=RECORDING)["ok"]
        while (state := until(conn, "meteor"))["job"]["running"]:
            pass
        assert state["job"]["found"] == NAME
        assert state["satdump"] is True
    (entry,) = json.loads(get(port, "/api/meteor")[2])["passes"]
    assert "orbit" not in entry
    status, headers, _ = get(port, f"/api/meteor/{NAME}/channel-1.png")
    assert (status, headers["content-type"]) == (200, "image/png")
    assert get(port, f"/api/meteor/{NAME}/preview.jpg")[1]["content-type"] == "image/jpeg"
    (folder / "secret.png").write_bytes(b"x")
    for bad in (f"{NAME}/pass.json", f"{NAME}/..%2F..%2Fsecret.png", "..%2F..%2Fx/secret.png"):
        assert get(port, f"/api/meteor/{bad}")[0] == 404
    status, _, body = get(port, f"/api/meteor/{NAME}/channel-1.png/map")
    assert status == 200
    mesh = json.loads(body)
    assert len(mesh["points"]) == len(mesh["y"])
    assert get(port, f"/api/meteor/{NAME}/channel-6.png/map")[0] == 404
    assert get(port, f"/api/meteor/{NAME}/channel-1.png/coast")[0] == 404  # no map in this test
    coast = tmp_path / "static" / "assets" / "map-fine-x.json"
    coast.write_bytes(meteor_scene.COAST.read_bytes())
    status, _, body = get(port, f"/api/meteor/{NAME}/channel-1.png/coast")
    assert (status, json.loads(body)) == (200, {"match": None})  # it shows no coast
    assert get(port, f"/api/meteor/{NAME}", "DELETE", Origin="https://evil.example")[0] == 403
    assert get(port, f"/api/meteor/{NAME}", "DELETE", **own)[0] == 204
    assert get(port, f"/api/meteor/{NAME}", "DELETE", **own)[0] == 404
    assert json.loads(get(port, "/api/meteor")[2])["passes"] == []


def test_nothing_that_is_stored_tells_the_location(setup: Setup) -> None:
    setup.install()
    setup.decode()
    stored = json.loads((setup.gallery.folder / NAME / "pass.json").read_text())
    assert set(stored) == {
        *("recording", "satellite", "name", "time", "freq", "rate", "snr_db"),
        *("missing", "northbound", "orbit", "geometry", "images"),
    }
