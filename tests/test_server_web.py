"""The web server over real sockets: access checks, commands, a stalled browser, the CLI."""

from __future__ import annotations

import asyncio
import http.client
import json
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")

from typer.testing import CliRunner
from websockets.exceptions import InvalidStatus
from websockets.sync.client import ClientConnection, connect

from radiokit.cli.main import app as cli
from radiokit.server import app as app_module
from radiokit.server.config import SourceConfig
from radiokit.server.engine import Engine
from radiokit.server.hub import Hub
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.runner import bind, make_server
from radiokit.server.security import LocalOnlyMiddleware, host_name

SIM = SourceConfig(kind="simulated", center_freq=100.1e6, sample_rate=1.024e6)


@pytest.fixture
def static(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "static"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><title>radiokit</title>")
    (root / "assets" / "app-1.js").write_text("1")
    (tmp_path / "secret.txt").write_text("secret")
    kwdefaults = app_module.create_app.__kwdefaults__
    monkeypatch.setitem(kwdefaults, "static_dir", root)
    return root


@pytest.fixture
def port(static: Path) -> Iterator[int]:
    sock = bind("127.0.0.1", 0)
    server, _ = make_server(
        "127.0.0.1", config=SIM, autostart=True, recordings=static.parent / "recordings"
    )
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
    thread.start()
    while not server.started:
        time.sleep(0.01)
    yield sock.getsockname()[1]
    server.should_exit = True
    thread.join(10)
    assert not thread.is_alive()


def ws(port: int, origin: str | None = "", **kw: Any) -> ClientConnection:
    if origin == "":
        origin = f"http://127.0.0.1:{port}"
    return connect(f"ws://127.0.0.1:{port}/ws", origin=origin, proxy=None, **kw)  # type: ignore[arg-type]


def until(conn: ClientConnection, kind: str) -> dict[str, Any]:
    """Next JSON message of ``kind``, skipping everything else."""
    end = time.monotonic() + 5
    while time.monotonic() < end:
        m = conn.recv(timeout=5)
        if isinstance(m, str) and (d := json.loads(m))["type"] == kind:
            return dict(d)
    raise AssertionError(f"no {kind} message")


def request(conn: ClientConnection, **cmd: Any) -> dict[str, Any]:
    conn.send(json.dumps({"id": 7, **cmd}))
    return until(conn, "reply")


def get(
    port: int, path: str, method: str = "GET", **headers: str
) -> tuple[int, dict[str, str], str]:
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request(method, path, headers=headers)
    r = c.getresponse()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read().decode(errors="replace")


def test_session(port: int) -> None:
    with ws(port) as conn:
        hello = json.loads(conn.recv(timeout=5))
        assert hello["type"] == "hello"
        assert {"airband", "fm_broadcast"} <= {p["name"] for p in hello["presets"]}
        while not until(conn, "state")["running"]:
            pass  # the page may connect before the radio has started
        assert request(conn, cmd="center", center_freq=100.3e6) == {
            "type": "reply",
            "id": 7,
            "ok": True,
        }
        while True:
            m = conn.recv(timeout=5)
            if isinstance(m, bytes):
                break
        assert request(conn, cmd="stop")["ok"] is True


def test_audio_is_sent_only_while_listening(port: int) -> None:
    with ws(port) as conn:
        assert request(conn, cmd="audio", on=True)["ok"] is True
        end, seconds = time.monotonic() + 5, 0.0
        while seconds < 0.3:
            assert time.monotonic() < end
            m = conn.recv(timeout=5)
            if isinstance(m, bytes) and m[0] == 2:
                seconds += (len(m) - 16) / 4 / 48_000
        request(conn, cmd="audio", on=False)
        kinds = [m[0] for _ in range(60) if isinstance(m := conn.recv(timeout=5), bytes)]
        assert 2 not in kinds


def test_a_change_is_visible_before_its_reply(port: int) -> None:
    """The page relies on this to switch from the value it asked for to the real one."""
    settings = {"freq": 100.0e6, "mode": "am"}
    with ws(port) as conn:
        for step in range(20):
            settings["freq"] = 100.0e6 + step
            conn.send(json.dumps({"id": step, "cmd": "receiver", "settings": settings}))
            state: dict[str, Any] = {}
            while True:
                m = conn.recv(timeout=5)
                d = json.loads(m) if isinstance(m, str) else {}
                if d.get("type") == "state":
                    state = d
                elif d.get("type") == "reply":
                    break
            assert state["receiver"]["freq"] == settings["freq"]


def test_invalid_commands_get_an_answer(port: int) -> None:
    with ws(port) as conn:
        r = request(conn, cmd="center", center_freq="high")
        assert (r["id"], r["ok"], r["error"]["code"]) == (7, False, "invalid")
        conn.send("not json")
        r = until(conn, "reply")
        assert (r["id"], r["ok"]) == (None, False)
        assert request(conn, cmd="stop")["ok"] is True  # still usable


def test_errors_that_nobody_expected_are_logged(caplog: pytest.LogCaptureFixture) -> None:
    def fail(*_: Any) -> None:
        raise ZeroDivisionError("a bug")

    engine: Any = SimpleNamespace(sensors=SimpleNamespace(set_own=fail), stop=fail)
    passes: Any = SimpleNamespace(update_orbit=fail)

    def answer(**command: Any) -> Any:
        text = json.dumps({"id": 7, **command})
        client: Any = None
        return asyncio.run(app_module._answer(engine, passes, None, text, client))

    for command in (
        {"cmd": "sensor", "key": "0" * 12, "name": "x"},
        {"cmd": "update_orbit"},
        {"cmd": "stop"},  # fails before the engine has it
    ):
        caplog.clear()
        assert answer(**command)["error"] == {"code": "internal", "message": "a bug"}
        (record,) = caplog.records
        assert record.levelname == "ERROR" and record.exc_info is not None
    # What the user can do something about is told, and not logged.
    caplog.clear()
    assert answer(cmd="meteor_cancel")["error"]["code"] == "invalid"
    assert not caplog.records


def test_a_connection_that_is_cancelled_leaves_nothing_behind() -> None:
    class Socket:
        async def accept(self) -> None: ...

        async def send_text(self, text: str) -> None: ...

        async def receive(self) -> None:
            await asyncio.Event().wait()

    async def scenario() -> None:
        before = asyncio.all_tasks()
        hub = Hub()
        app = app_module.create_app(Engine(hub), hub)
        route: Any = next(r for r in app.routes if getattr(r, "path", "") == "/ws")
        connection = asyncio.create_task(route.endpoint(Socket()))
        while len(asyncio.all_tasks() - before) < 3:  # the connection and its two
            await asyncio.sleep(0.01)
        assert len(hub._clients) == 1
        connection.cancel()
        with pytest.raises(asyncio.CancelledError):
            await connection
        assert asyncio.all_tasks() == before
        assert not hub._clients

    asyncio.run(asyncio.wait_for(scenario(), 10))


@pytest.mark.parametrize(
    "origin", [None, "null", "http://evil.example", "http://127.0.0.1:1", "http://localhost"]
)
def test_other_websites_cannot_connect(port: int, origin: str | None) -> None:
    with pytest.raises(InvalidStatus) as info, ws(port, origin):
        pass
    assert info.value.response.status_code == 403


def test_dns_rebinding_is_refused(port: int) -> None:
    evil = f"evil.example:{port}"
    with (
        pytest.raises(InvalidStatus),
        ws(port, f"http://{evil}", additional_headers={"Host": evil}),
    ):
        pass
    assert get(port, "/", Host=evil)[0] == 403
    assert get(port, "/", Host=f"localhost:{port}")[0] == 200


def test_static_files(port: int) -> None:
    status, headers, body = get(port, "/")
    assert (status, "radiokit" in body, headers["cache-control"]) == (200, True, "no-cache")
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert "immutable" in get(port, "/assets/app-1.js")[1]["cache-control"]
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt", "/docs"):
        assert get(port, path)[0] == 404, path
    assert get(port, "/", method="POST")[0] == 403  # no Origin


def test_a_stalled_browser_affects_nobody_else(port: int) -> None:
    with ws(port, close_timeout=0.2) as stalled, ws(port) as healthy:
        request(stalled, cmd="spectrum", settings={"nfft": 16384, "rows_per_s": 100})
        # `stalled` never reads or acknowledges again; `healthy` must not notice.
        end, seqs = time.monotonic() + 2, []
        while time.monotonic() < end:
            m = healthy.recv(timeout=5)
            if isinstance(m, bytes):
                seqs.append(int.from_bytes(m[4:8], "little"))
                healthy.send(json.dumps({"cmd": "ack", "seq": seqs[-1]}))
        assert len(seqs) > 120
        assert seqs == list(range(seqs[0], seqs[0] + len(seqs)))
        assert until(healthy, "stats")["skipped_blocks"] == 0


# -- access rules in isolation -----------------------------------------------------------------
@pytest.mark.parametrize(
    ("authority", "expected"),
    [
        ("localhost", "localhost"),
        ("LOCALHOST:80", "localhost"),
        ("[::1]:8073", "::1"),
        ("127.0.0.1:x", None),
        ("a@localhost", None),
        ("localhost/x", None),
        ("", None),
    ],
)
def test_host_name(authority: str, expected: str | None) -> None:
    assert host_name(authority) == expected


def refusal(host: str, bind_host: str = "127.0.0.1", extra: tuple[str, ...] = ()) -> str | None:
    async def nothing(*_: Any) -> None: ...

    scope = {"type": "http", "method": "GET", "headers": [(b"host", host.encode())]}
    return LocalOnlyMiddleware(nothing, bind_host, extra).refusal(scope)


def test_lan_access_rules() -> None:
    assert refusal("192.168.1.5:8073") is not None
    assert refusal("192.168.1.5:8073", "0.0.0.0") is None
    assert refusal("evil.example", "0.0.0.0") is not None  # a name could be rebound
    assert refusal("shack.local", "0.0.0.0", ("shack.local",)) is None


# -- command line ------------------------------------------------------------------------------
def test_cli_reports_a_port_in_use() -> None:
    with bind("127.0.0.1", 0) as sock:
        sock.listen()
        port = sock.getsockname()[1]
        result = CliRunner().invoke(cli, ["ui", "--no-open", "--port", str(port)])
    assert result.exit_code == 1
    assert "cannot listen" in result.output


def test_cli_rejects_bad_settings() -> None:
    result = CliRunner().invoke(cli, ["ui", "--no-open", "--freq", "7.1M"])
    assert result.exit_code == 1
    assert "direct sampling" in result.output.replace("\n", " ")


# -- recordings ------------------------------------------------------------------------------
def api(port: int, path: str = "") -> Any:
    status, _, body = get(port, f"/api/recordings{path}")
    assert status == 200, body
    return json.loads(body)


def delete(port: int, name: str, origin: str | None = None) -> int:
    headers = {"Origin": f"http://127.0.0.1:{port}" if origin is None else origin}
    return get(port, f"/api/recordings/{name}", "DELETE", **headers)[0]


def test_record_download_play_and_delete(port: int, tmp_path: Path) -> None:
    assert api(port)["recordings"] == []
    assert api(port)["folder"] == str(tmp_path / "recordings")
    with ws(port) as conn:
        assert request(conn, cmd="record", iq=False, audio=False)["error"]["code"] == "invalid"
        assert request(conn, cmd="record", iq=True, audio=True)["ok"] is True
        while (until(conn, "stats")["recording"] or {"seconds": 0})["seconds"] < 0.5:
            pass
        assert api(port)["recordings"] == []
        assert request(conn, cmd="stop_recording")["ok"] is True
        while until(conn, "state")["recordings_rev"] < 1:
            pass
        audio, iq = sorted(api(port)["recordings"], key=lambda r: r["kind"])

        status, headers, body = get(port, f"/api/recordings/{iq['id']}/meta")
        assert status == 200
        assert json.loads(body)["global"]["core:sample_rate"] == 1.024e6
        assert headers["content-disposition"] == f'attachment; filename="{iq["id"]}"'
        assert headers["cross-origin-resource-policy"] == "same-origin"
        size = iq["bytes"] - len(body)
        path = f"/api/recordings/{iq['id']}/data"
        status, headers, _ = get(port, path, Range="bytes=0-0")
        assert (status, headers["content-range"]) == (206, f"bytes 0-0/{size}")
        status, headers, body = get(port, f"/api/recordings/{audio['id']}/audio", Range="bytes=0-3")
        assert (status, body) == (206, "RIFF")  # what lets the browser seek
        assert headers["content-type"] == "audio/wav"

        source = {"kind": "recording", "recording": iq["id"]}
        assert request(conn, cmd="start", source=source)["ok"] is True
        assert delete(port, iq["id"]) == 409  # in use
        assert request(conn, cmd="playback", paused=True, position_s=0.1)["ok"] is True
        assert request(conn, cmd="stop")["ok"] is True
    for origin in ("https://evil.example", "null", ""):
        assert delete(port, audio["id"], origin) == 403
    assert len(api(port)["recordings"]) == 2
    assert delete(port, audio["id"]) == 204
    assert delete(port, iq["id"]) == 204
    assert delete(port, iq["id"]) == 404
    assert list((tmp_path / "recordings").iterdir()) == []


@pytest.mark.parametrize(
    "path",
    [
        "../secret.txt/audio",
        "..%2Fsecret.txt/audio",
        "%2e%2e%2fsecret.txt/audio",
        "..%5csecret.txt/audio",
        "link.wav/audio",
        "a.wav/data",
        "a.wav/..%2f..%2fsecret.txt",
        "a.wav%00/audio",
        "//etc/passwd/audio",
    ],
)
def test_files_outside_the_recordings_folder_are_out_of_reach(
    port: int, tmp_path: Path, path: str
) -> None:
    folder = tmp_path / "recordings"
    folder.mkdir(exist_ok=True)
    (folder / "a.wav").write_bytes(b"x")
    (folder / "link.wav").symlink_to(tmp_path / "secret.txt")
    status, _, body = get(port, f"/api/recordings/{path}")
    assert status == 404
    assert "secret" not in body.replace("secret.txt", "")
    name = path.rsplit("/", 1)[0]
    if name != "a.wav":
        assert delete(port, name) in (404, 405)
    assert (tmp_path / "secret.txt").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("sig", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_quitting_completes_the_recording(tmp_path: Path, sig: str) -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    command = "from radiokit.cli.main import app; app()"
    args = ["ui", "--simulate", "--no-open", "--port", str(port), "--recordings", str(tmp_path)]
    process = subprocess.Popen([sys.executable, "-c", command, *args], stdout=subprocess.DEVNULL)
    try:
        end = time.monotonic() + 20
        while True:
            try:
                conn = ws(port)
                break
            except OSError:
                assert time.monotonic() < end
                time.sleep(0.05)
        with conn:
            assert request(conn, cmd="record", iq=True, audio=True)["ok"] is True
            while (until(conn, "stats")["recording"] or {"seconds": 0})["seconds"] < 0.3:
                pass
            process.send_signal(getattr(signal, sig))
            process.wait(15)
    finally:
        process.kill()
    listed = RecordingLibrary(tmp_path).list()
    assert [r["problem"] for r in listed] == [None, None]
    (meta,) = tmp_path.glob("*.sigmf-meta")
    assert "core:sha512" in json.loads(meta.read_text())["global"]
