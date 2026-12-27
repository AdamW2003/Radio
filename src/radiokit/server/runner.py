"""Run the web server (what ``radio ui`` calls)."""

from __future__ import annotations

import os
import signal
import socket
import sys
import threading
import time
import webbrowser
from collections.abc import Iterable
from pathlib import Path

import uvicorn

from radiokit.server.aircraft import AircraftService
from radiokit.server.app import create_app
from radiokit.server.balloons import BalloonService
from radiokit.server.config import SourceConfig, SstvSettings
from radiokit.server.echoes import EchoService
from radiokit.server.engine import Engine
from radiokit.server.gallery import Gallery
from radiokit.server.hub import Hub
from radiokit.server.meteor import MeteorGallery, MeteorService
from radiokit.server.packets import PacketService
from radiokit.server.passes import PassService, config_dir
from radiokit.server.rds import RdsService
from radiokit.server.receiver import ReceiverSettings
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.scan import ScanService
from radiokit.server.sensors import SensorService
from radiokit.server.ships import ShipService
from radiokit.server.sstv import SstvService

__all__ = ["DEFAULT_PORT", "bind", "browser_available", "make_server", "serve"]

DEFAULT_PORT = 8073


def bind(host: str, port: int) -> socket.socket:
    """Reserve the listening address up front, so a port in use is a clear error.

    Raises:
        OSError: If the address cannot be used.
    """
    family, kind, proto, _, address = socket.getaddrinfo(
        host, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE
    )[0]
    sock = socket.socket(family, kind, proto)
    try:
        if sys.platform != "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(address)
    except OSError:
        sock.close()
        raise
    return sock


def browser_available() -> bool:
    """Whether opening a graphical browser makes sense (not over SSH, for example)."""
    if sys.platform in ("darwin", "win32"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def make_server(
    host: str,
    *,
    config: SourceConfig | None = None,
    receiver: ReceiverSettings | None = None,
    autostart: bool = False,
    extra_hosts: Iterable[str] = (),
    recordings: str | Path = "recordings",
    preset_decoder: str | None = None,
) -> tuple[uvicorn.Server, Engine]:
    """Wire up engine, hub, application and server."""
    hub = Hub()
    library = RecordingLibrary(recordings)
    sstv = SstvService(hub, library, Gallery(library.folder / "sstv"))
    aircraft, ships, balloons = AircraftService(hub), ShipService(hub), BalloonService(hub)
    packets = PacketService(hub, library)
    echoes = EchoService(hub, clips=library.folder / "echoes")
    engine = Engine(
        hub,
        config=config,
        receiver=receiver,
        library=library,
        sstv=sstv,
        aircraft=aircraft,
        scanner=ScanService(hub),
        ships=ships,
        balloons=balloons,
        sensors=SensorService(hub, config_dir() / "sensors.json"),
        packets=packets,
        echoes=echoes,
        rds=RdsService(hub),
    )
    if config is not None and preset_decoder == "sstv" and receiver is not None:
        sstv.configure(SstvSettings(on=True, freq=receiver.freq))

    passes = PassService(hub, engine, sstv, packets=packets)
    meteor = MeteorService(hub, library, MeteorGallery(library.folder / "meteor"))
    for service in (aircraft, ships, balloons, packets):
        service.location = lambda: passes.settings.location
    echoes.location, echoes.orbits = (lambda: passes.settings.location), passes.orbits

    def ready() -> None:
        if autostart and config is not None:
            engine.start(config)  # a failure is shown in the browser

    app = create_app(
        engine,
        hub,
        bind_host=host,
        extra_hosts=extra_hosts,
        passes=passes,
        meteor=meteor,
        on_ready=ready,
    )
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            log_config=None,  # keep the CLI's logging setup
            log_level="warning",
            access_log=False,
            ws_max_size=64 * 1024,  # commands are tiny
            ws_per_message_deflate=False,  # rows are noise: compression costs time, saves nothing
            timeout_graceful_shutdown=2,
            server_header=False,
        )
    )
    return server, engine


def _open_when_ready(server: uvicorn.Server, url: str) -> None:
    while not server.started:
        if server.should_exit:
            return
        time.sleep(0.05)
    webbrowser.open(url)


def serve(
    sock: socket.socket,
    host: str,
    *,
    config: SourceConfig | None = None,
    receiver: ReceiverSettings | None = None,
    autostart: bool = False,
    extra_hosts: Iterable[str] = (),
    recordings: str | Path = "recordings",
    preset_decoder: str | None = None,
    open_url: str | None = None,
) -> None:
    """Serve on ``sock`` until interrupted. The source is closed on every way out."""

    server, engine = make_server(
        host,
        config=config,
        receiver=receiver,
        autostart=autostart,
        extra_hosts=extra_hosts,
        recordings=recordings,
        preset_decoder=preset_decoder,
    )
    if (
        hasattr(signal, "SIGHUP")
        and threading.current_thread() is threading.main_thread()
        and signal.getsignal(signal.SIGHUP) != signal.SIG_IGN  # nohup
    ):
        # Closing the terminal must shut down properly too, or a recording stays incomplete.
        signal.signal(signal.SIGHUP, server.handle_exit)
    if open_url is not None:
        threading.Thread(target=_open_when_ready, args=(server, open_url), daemon=True).start()
    try:
        server.run(sockets=[sock])
    except KeyboardInterrupt:
        pass  # uvicorn re-raises Ctrl+C after shutting down cleanly
    finally:
        engine.close()
        sock.close()
