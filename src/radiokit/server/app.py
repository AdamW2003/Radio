"""The web application: static frontend plus one WebSocket."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from collections.abc import AsyncIterator, Callable, Iterable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.responses import Response
from starlette.types import Scope

from radiokit import __version__
from radiokit.config.presets import load_presets
from radiokit.server.config import (
    FFT_SIZES,
    MAX_ROWS_PER_S,
    MIN_ROWS_PER_S,
    preset_summary,
    rate_options,
)
from radiokit.server.engine import Engine, EngineError
from radiokit.server.hub import ClientChannel, Hub
from radiokit.server.protocol import (
    PROTOCOL_VERSION,
    Ack,
    Center,
    EngineCommand,
    Listen,
    Playback,
    SetBiasTee,
    SetGain,
    SetPpm,
    SetReceiver,
    SetSpectrum,
    Start,
    StartRecording,
    Stop,
    StopRecording,
    parse_command,
)
from radiokit.server.receiver import mode_options
from radiokit.server.security import LocalOnlyMiddleware

__all__ = ["STATIC_DIR", "create_app"]

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"
#: How long a browser waits for a command. Longer than the engine's own device timeout.
_COMMAND_TIMEOUT_S = 10.0

_NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>radiokit</title>
<p>The browser interface has not been built. In a source checkout, run <code>make ui</code>
(needs Node.js), then reload this page. Released packages already include it."""


class _Frontend(StaticFiles):
    """Static files; hashed assets are cached forever, everything else is revalidated."""

    def file_response(
        self,
        full_path: str | os.PathLike[str],
        stat_result: os.stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        hashed = Path(full_path).parent.name == "assets"
        response.headers["cache-control"] = (
            "public, max-age=31536000, immutable" if hashed else "no-cache"
        )
        return response


def _hello() -> str:
    presets = []
    try:
        for preset in load_presets().values():
            try:
                presets.append(preset_summary(preset))
            except ValueError as exc:  # valid for the CLI, but nothing the dongle can tune
                log.warning("preset %r is not usable here: %s", preset.name, exc)
    except ValueError as exc:  # broken user file: the UI still works without presets
        log.warning("%s", exc)
    return json.dumps(
        {
            "type": "hello",
            "version": __version__,
            "protocol": PROTOCOL_VERSION,
            "presets": presets,
            "modes": mode_options(),
            "sample_rates": rate_options(),
            "fft_sizes": FFT_SIZES,
            "rows_per_s": [MIN_ROWS_PER_S, MAX_ROWS_PER_S],
        }
    )


def _dispatch(engine: Engine, cmd: EngineCommand) -> Future[None]:
    match cmd:
        case Start():
            return engine.start(cmd.source, cmd.receiver)
        case Stop():
            return engine.stop()
        case Center():
            return engine.set_center(cmd.center_freq)
        case SetReceiver():
            return engine.set_receiver(cmd.settings)
        case SetGain():
            return engine.set_gain(cmd.gain)
        case SetPpm():
            return engine.set_ppm(cmd.ppm)
        case SetBiasTee():
            return engine.set_bias_tee(cmd.on, confirmed=cmd.confirmed)
        case SetSpectrum():
            return engine.set_spectrum(cmd.settings)
        case StartRecording():
            return engine.start_recording(iq=cmd.iq, audio=cmd.audio)
        case StopRecording():
            return engine.stop_recording()
        case Playback():
            return engine.set_playback(cmd.paused, cmd.position_s)


def _add_recordings_api(app: FastAPI, engine: Engine) -> None:
    """List, download and delete recordings. Deleting needs our own Origin (see security)."""
    library = engine.library

    def overview() -> dict[str, Any]:
        return {
            "folder": str(library.folder),
            "free_bytes": library.free_bytes(),
            "recordings": library.list(),
        }

    @app.get("/api/recordings")
    async def list_recordings() -> JSONResponse:
        try:
            content = await asyncio.to_thread(overview)
        except OSError as exc:
            message = f"Could not read {library.folder}: {exc.strerror}"
            return JSONResponse({"message": message}, 500)
        return JSONResponse(content, headers={"cache-control": "no-store"})

    @app.get("/api/recordings/{recording_id}/{role}")
    async def download(recording_id: str, role: str) -> Response:
        """``role`` is ``meta``, ``data`` or ``audio``. Supports ranges, so audio can seek."""
        try:
            path = (await asyncio.to_thread(library.files, recording_id))[role]
        except (OSError, KeyError):
            return JSONResponse({"message": "This recording no longer exists."}, 404)
        media_type = {"meta": "application/json", "audio": "audio/wav"}.get(
            role, "application/octet-stream"
        )
        return FileResponse(
            path, media_type=media_type, filename=path.name, headers={"cache-control": "no-cache"}
        )

    @app.delete("/api/recordings/{recording_id}")
    async def delete(recording_id: str) -> Response:
        try:
            await asyncio.wrap_future(engine.check_deletable(recording_id))
            await asyncio.to_thread(library.delete, recording_id)
        except EngineError as exc:
            return JSONResponse({"message": exc.message}, 409)
        except FileNotFoundError:
            return JSONResponse({"message": "This recording no longer exists."}, 404)
        except OSError as exc:
            return JSONResponse({"message": f"Could not delete it: {exc.strerror}"}, 500)
        finally:
            engine.recordings_changed()
        return Response(status_code=204)


def _request_id(text: str) -> int | None:
    """The id of a message that failed validation, if it has a usable one."""
    try:
        value = json.loads(text)["id"]
    except (ValueError, TypeError, KeyError, RecursionError):
        return None
    return value if type(value) is int else None


async def _answer(engine: Engine, text: str, client: ClientChannel) -> dict[str, Any] | None:
    """Run one incoming message and build the reply (``None`` for acknowledgements)."""
    try:
        cmd = parse_command(text)
    except ValidationError as exc:
        first = exc.errors(include_url=False, include_context=False, include_input=False)[0]
        where = ".".join(str(p) for p in first["loc"])
        message = f"{where}: {first['msg']}" if where else first["msg"]
        error = {"code": "invalid", "message": message}
        return {"type": "reply", "id": _request_id(text), "ok": False, "error": error}
    if isinstance(cmd, Ack):
        client.ack(cmd.seq)
        return None
    reply: dict[str, Any] = {"type": "reply", "id": cmd.id, "ok": True}
    if isinstance(cmd, Listen):
        client.listen(cmd.on)
        return reply
    try:
        future = asyncio.wrap_future(_dispatch(engine, cmd))
        await asyncio.wait_for(future, _COMMAND_TIMEOUT_S)
    except EngineError as exc:
        reply |= {"ok": False, "error": {"code": exc.code, "message": exc.message}}
    except TimeoutError:
        message = "the radio did not respond in time"
        reply |= {"ok": False, "error": {"code": "timeout", "message": message}}
    except Exception as exc:  # already logged by the engine
        reply |= {"ok": False, "error": {"code": "internal", "message": str(exc)}}
    return reply


def create_app(
    engine: Engine,
    hub: Hub,
    *,
    bind_host: str = "127.0.0.1",
    extra_hosts: Iterable[str] = (),
    static_dir: Path = STATIC_DIR,
    on_ready: Callable[[], None] | None = None,
) -> FastAPI:
    """Build the application. It launches ``engine`` on startup and closes it on shutdown."""

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        engine.launch()
        if on_ready is not None:
            on_ready()
        try:
            yield
        finally:
            await asyncio.to_thread(engine.close)

    # No API docs pages: they load scripts from a CDN.
    app = FastAPI(title="radiokit", lifespan=lifespan, openapi_url=None)
    app.add_middleware(LocalOnlyMiddleware, bind_host=bind_host, extra_hosts=tuple(extra_hosts))

    @app.websocket("/ws")
    async def websocket(ws: WebSocket) -> None:
        await ws.accept()
        client = ClientChannel(asyncio.get_running_loop())

        async def push() -> None:
            while True:
                for message in await client.next_messages():
                    if isinstance(message, str):
                        await ws.send_text(message)
                    else:
                        await ws.send_bytes(message)

        async def serve() -> None:
            while True:
                message = await ws.receive()
                if message["type"] == "websocket.disconnect":
                    return
                text = message.get("text")
                if text is None:
                    await ws.close(1003, "text messages only")
                    return
                reply = await _answer(engine, text, client)
                if reply is not None:
                    await client.put_reply(json.dumps(reply))

        pusher: asyncio.Task[None] | None = None
        try:
            await ws.send_text(await asyncio.to_thread(_hello))
            hub.connect(client)
            pusher = asyncio.create_task(push())
            server = asyncio.create_task(serve())
            done, _ = await asyncio.wait({pusher, server}, return_when=asyncio.FIRST_COMPLETED)
            server.cancel()
            for task in done:
                task.result()
        except (WebSocketDisconnect, RuntimeError) as exc:  # browser went away mid-send
            log.debug("websocket ended: %s", exc)
        finally:
            hub.disconnect(client)
            if pusher is not None:
                pusher.cancel()

    _add_recordings_api(app, engine)

    if (static_dir / "index.html").is_file():
        app.mount("/", _Frontend(directory=static_dir, html=True))
    else:

        @app.get("/")
        async def not_built() -> HTMLResponse:
            return HTMLResponse(_NOT_BUILT, status_code=503)

    return app
