"""The web application: static frontend plus one WebSocket."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import logging
import os
from collections.abc import AsyncIterator, Callable, Iterable
from concurrent.futures import Future
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.responses import Response
from starlette.types import Scope

from radiokit import __version__
from radiokit.config.presets import load_presets
from radiokit.meteors.transmitters import Transmitter, load_transmitters
from radiokit.server.config import (
    FFT_SIZES,
    MAX_ROWS_PER_S,
    MIN_ROWS_PER_S,
    preset_summary,
    rate_options,
)
from radiokit.server.echoclips import ClipSettings
from radiokit.server.echoes import EchoService
from radiokit.server.engine import Engine, EngineError
from radiokit.server.filejob import JobError
from radiokit.server.hub import ClientChannel, Hub
from radiokit.server.meteor import MeteorError, MeteorService
from radiokit.server.packets import PacketService
from radiokit.server.passes import PassService
from radiokit.server.protocol import (
    PROTOCOL_VERSION,
    Ack,
    CancelDecoding,
    CancelMeteor,
    CancelPackets,
    Center,
    ClearScan,
    DecodeMeteor,
    DecodePackets,
    DecodeRecording,
    EngineCommand,
    Listen,
    ListenForMeteors,
    ListenTo,
    MeteorCommand,
    PacketCommand,
    PassCommand,
    Playback,
    RecordPass,
    Scan,
    SetAutoRecord,
    SetBiasTee,
    SetClips,
    SetGain,
    SetLocation,
    SetPpm,
    SetReceiver,
    SetSatellite,
    SetSatelliteOrder,
    SetSensor,
    SetSpectrum,
    SetSstv,
    SstvCommand,
    Start,
    StartRecording,
    Stop,
    StopRecording,
    Track,
    UpdateOrbit,
    parse_command,
)
from radiokit.server.receiver import mode_options
from radiokit.server.scanplan import scan_options
from radiokit.server.security import LocalOnlyMiddleware
from radiokit.server.sensors import SensorError, SensorService, sensor_options
from radiokit.server.sstv import SstvError, SstvService, mode_choices
from radiokit.server.swath import SwathError

__all__ = ["STATIC_DIR", "create_app"]

log = logging.getLogger(__name__)

T = TypeVar("T")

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
            "sstv_modes": mode_choices(),
            "sample_rates": rate_options(),
            "fft_sizes": FFT_SIZES,
            "rows_per_s": [MIN_ROWS_PER_S, MAX_ROWS_PER_S],
            "scan": scan_options(),
            "sensors": sensor_options(),
        }
    )


def _transmitter(cmd: ListenForMeteors) -> Transmitter:
    """What to listen to for echoes."""
    if cmd.freq is not None:
        name = f"{cmd.freq / 1e6:.3f} MHz"
        return Transmitter(id="own", name=name, freq=cmd.freq, kind=cmd.kind)
    problem = "There is no such transmitter."
    try:
        known = load_transmitters()
    except ValueError as exc:  # a mistake in the user's own list doesn't matter for the others
        problem = str(exc)
        known = load_transmitters(own=False)
    if cmd.transmitter not in known:
        raise EngineError("invalid", problem)
    return known[cmd.transmitter]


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
        case Track():
            if cmd.on and cmd.what == "sensors":
                return engine.start_sensors(cmd.sensor_band)
            if cmd.on:
                return engine.start_tracking(cmd.what, cmd.freq)
            return engine.stop_tracking(cmd.what)
        case Scan():
            if cmd.on:
                return engine.start_scanning(cmd.scan_band, cmd.threshold_db)
            return engine.stop_scanning()
        case ListenForMeteors():
            return engine.start_echoes(_transmitter(cmd)) if cmd.on else engine.stop_echoes()
        case ListenTo():
            return engine.listen_to(cmd.settings)


def _add_recordings_api(app: FastAPI, engine: Engine, meteor: MeteorService | None) -> None:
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
    async def delete_recording(recording_id: str) -> Response:
        if meteor is not None and meteor.busy_with(recording_id):
            return JSONResponse({"message": "Images are being made from it. Stop that first."}, 409)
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


def _add_sstv_api(app: FastAPI, sstv: SstvService) -> None:
    """Received pictures: list, view and delete."""
    gone = "This picture no longer exists."

    @app.get("/api/sstv")
    async def list_pictures() -> JSONResponse:
        try:
            pictures = await asyncio.to_thread(sstv.gallery.list)
        except OSError as exc:
            message = f"Could not read {sstv.gallery.folder}: {exc.strerror}"
            return JSONResponse({"message": message}, 500)
        content = {"folder": str(sstv.gallery.folder), "pictures": pictures}
        return JSONResponse(content, headers={"cache-control": "no-store"})

    @app.get("/api/sstv/live")
    async def live_picture() -> Response:
        """The picture being received, for browsers that connect halfway through it."""
        data = await asyncio.to_thread(sstv.live_png)
        if data is None:
            return JSONResponse({"message": "No picture is being received."}, 404)
        return Response(data, media_type="image/png", headers={"cache-control": "no-store"})

    @app.get("/api/sstv/pictures/{picture_id}")
    async def picture(picture_id: str) -> Response:
        try:
            path = await asyncio.to_thread(sstv.gallery.file, picture_id)
        except OSError:
            return JSONResponse({"message": gone}, 404)
        return FileResponse(path, media_type="image/png", headers={"cache-control": "no-cache"})

    @app.delete("/api/sstv/pictures/{picture_id}")
    async def delete_picture(picture_id: str) -> Response:
        try:
            await asyncio.to_thread(sstv.gallery.delete, picture_id)
        except FileNotFoundError:
            return JSONResponse({"message": gone}, 404)
        except OSError as exc:
            return JSONResponse({"message": f"Could not delete it: {exc.strerror}"}, 500)
        finally:
            sstv.deleted(picture_id)
        return Response(status_code=204)


def _add_echo_api(app: FastAPI, echoes: EchoService) -> None:
    """Echoes of meteors: transmitters, details, and the latest spectrum."""
    fresh = {"cache-control": "no-store"}

    @app.get("/api/echoes/transmitters")
    async def transmitters() -> JSONResponse:
        """Contains distances and directions from the stored location: only for this browser."""
        return JSONResponse(await asyncio.to_thread(echoes.transmitters), headers=fresh)

    @app.get("/api/echoes/spectrum")
    async def spectrum() -> Response:
        rows = await asyncio.to_thread(echoes.rows)
        return Response(rows, media_type="application/octet-stream", headers=fresh)

    @app.get("/api/echoes/history")
    async def history(
        source: Literal["rtlsdr", "simulated"] = "rtlsdr",
        freq: float | None = None,
        days: Annotated[int, Query(ge=1, le=400)] = 35,
    ) -> JSONResponse:
        return JSONResponse(
            await asyncio.to_thread(echoes.history, source, freq, days), headers=fresh
        )

    @app.get("/api/echoes/showers")
    async def showers() -> JSONResponse:
        return JSONResponse(await asyncio.to_thread(echoes.showers), headers=fresh)

    @app.get("/api/echoes/export/{what}.csv")
    def export(
        what: Literal["echoes", "hours"],
        freq: float,
        source: Literal["rtlsdr", "simulated"] = "rtlsdr",
    ) -> StreamingResponse:
        """Times and measurements. No location, and nothing that was calculated from it."""
        simulated = "simulated-" if source == "simulated" else ""
        name = f"{simulated}meteors-{what}-{freq / 1e6:.3f}MHz.csv"
        return StreamingResponse(
            echoes.export(what, source, freq),
            media_type="text/csv; charset=utf-8",
            headers=fresh | {"content-disposition": f'attachment; filename="{name}"'},
        )

    @app.get("/api/echoes/{echo_id}/clip.wav")
    async def clip(echo_id: int) -> Response:
        found = await asyncio.to_thread(echoes.clip, echo_id)
        if found is None:
            return JSONResponse({"message": "Its sound is no longer kept."}, 404)
        name, wav = found
        as_file = {"content-disposition": f'inline; filename="{name}"'}
        return Response(wav, media_type="audio/wav", headers=fresh | as_file)

    @app.get("/api/echoes/{echo_id}")
    async def details(echo_id: int) -> JSONResponse:
        found = await asyncio.to_thread(echoes.details, echo_id)
        if found is None:
            return JSONResponse({"message": "Its spectrum is no longer kept."}, 404)
        return JSONResponse(found, headers=fresh)


def _add_sensor_api(app: FastAPI, sensors: SensorService) -> None:
    """What a sensor has sent since listening was started, for charts."""

    @app.get("/api/sensors/{key}/history")
    async def history(key: str) -> JSONResponse:
        found = await asyncio.to_thread(sensors.history, key)
        if found is None:
            return JSONResponse({"message": "This sensor is no longer in the list."}, 404)
        return JSONResponse(found, headers={"cache-control": "no-store"})


def _add_meteor_api(app: FastAPI, meteor: MeteorService, static_dir: Path) -> None:
    """Images of weather satellites: list, view and delete."""
    gallery = meteor.gallery
    gone = "These images no longer exist."

    @app.get("/api/meteor")
    async def list_passes() -> JSONResponse:
        try:
            passes = await asyncio.to_thread(gallery.list)
            await asyncio.to_thread(meteor.look)  # it may have been installed meanwhile
        except OSError as exc:
            message = f"Could not read {gallery.folder}: {exc.strerror}"
            return JSONResponse({"message": message}, 500)
        content = {"folder": str(gallery.folder), "passes": passes}
        return JSONResponse(content, headers={"cache-control": "no-store"})

    @app.get("/api/meteor/{pass_id}/{name}")
    async def image(pass_id: str, name: str) -> Response:
        try:
            path = await asyncio.to_thread(gallery.file, pass_id, name)
        except OSError:
            return JSONResponse({"message": gone}, 404)
        media_type = "image/jpeg" if path.suffix == ".jpg" else "image/png"
        return FileResponse(path, media_type=media_type, headers={"cache-control": "no-cache"})

    @app.get("/api/meteor/{pass_id}/{name}/map")
    async def place(pass_id: str, name: str) -> Response:
        """Where on the ground the image is, see :meth:`radiokit.server.swath.Swath.mesh`."""
        try:
            swath = await asyncio.to_thread(meteor.place, pass_id, name)
            return JSONResponse(await asyncio.to_thread(swath.mesh))
        except SwathError as exc:
            return JSONResponse({"message": str(exc)}, 409)
        except (OSError, ValueError):
            return JSONResponse({"message": gone}, 404)

    @app.get("/api/meteor/{pass_id}/{name}/coast")
    async def compare(pass_id: str, name: str) -> Response:
        """How far coastlines in the image are from the map's: ``match``, or null."""
        coast = next(iter(sorted(static_dir.glob("assets/map-fine-*.json"))), None)
        if coast is None:
            return JSONResponse({"message": "The map has not been built."}, 404)
        try:
            found = await asyncio.to_thread(meteor.compare, pass_id, name, coast)
        except SwathError as exc:
            return JSONResponse({"message": str(exc)}, 409)
        except (OSError, ValueError):
            return JSONResponse({"message": gone}, 404)
        return JSONResponse({"match": found and dataclasses.asdict(found)})

    @app.delete("/api/meteor/{pass_id}")
    async def delete_pass(pass_id: str) -> Response:
        try:
            await asyncio.to_thread(gallery.delete, pass_id)
        except FileNotFoundError:
            return JSONResponse({"message": gone}, 404)
        except OSError as exc:
            return JSONResponse({"message": f"Could not delete them: {exc.strerror}"}, 500)
        finally:
            meteor.deleted()
        return Response(status_code=204)


def _run_meteor_command(meteor: MeteorService | None, cmd: MeteorCommand) -> None:
    """Carry out a command about weather images (reads files, so not on the event loop)."""
    if meteor is None:
        raise EngineError("invalid", "Weather images are not available")
    try:
        match cmd:
            case DecodeMeteor():
                meteor.decode(cmd.recording)
            case CancelMeteor():
                meteor.cancel()
    except MeteorError as exc:
        raise EngineError("invalid", str(exc)) from exc


def _run_sstv_command(sstv: SstvService | None, cmd: SstvCommand) -> None:
    """Carry out an SSTV command (reads files, so not on the event loop)."""
    if sstv is None:
        raise EngineError("invalid", "SSTV is not available")
    try:
        match cmd:
            case SetSstv():
                sstv.configure(cmd.settings)
            case DecodeRecording():
                sstv.decode_file(cmd.recording)
            case CancelDecoding():
                sstv.cancel_file()
    except SstvError as exc:
        raise EngineError("invalid", str(exc)) from exc


def _run_packet_command(packets: PacketService | None, cmd: PacketCommand) -> None:
    """Carry out a command about packets (reads files, so not on the event loop)."""
    if packets is None:
        raise EngineError("invalid", "Packet radio is not available")
    try:
        match cmd:
            case DecodePackets():
                packets.decode_file(cmd.recording)
            case CancelPackets():
                packets.cancel_file()
    except JobError as exc:
        raise EngineError("invalid", str(exc)) from exc


def _set_clips(echoes: EchoService | None, settings: ClipSettings) -> None:
    """Choose whether clips of echoes are saved (writes a file, so not on the event loop)."""
    if echoes is None:
        raise EngineError("invalid", "Listening for meteors is not available")
    try:
        echoes.set_clips(settings)
    except OSError as exc:
        raise EngineError("invalid", f"It could not be saved: {exc.strerror}") from exc


def _set_sensor(sensors: SensorService | None, cmd: SetSensor) -> None:
    """Name a sensor or mark it as one's own (writes a file, so not on the event loop)."""
    if sensors is None:
        raise EngineError("invalid", "Listening for sensors is not available")
    try:
        sensors.set_own(cmd.key, cmd.changes)
    except SensorError as exc:
        raise EngineError("invalid", str(exc)) from exc


def _run_pass_command(passes: PassService | None, cmd: PassCommand) -> None:
    """Carry out a command about passes (may write a file, so not on the event loop)."""
    if passes is None:
        raise EngineError("invalid", "Pass prediction is not available")
    try:
        match cmd:
            case SetLocation():
                passes.set_location(cmd.location)
            case SetAutoRecord():
                passes.set_auto_record(cmd.on, cmd.min_elevation)
            case SetSatellite():
                passes.set_satellite(
                    cmd.satellite, cmd.shown, cmd.downlink, cmd.auto_record, cmd.min_elevation
                )
            case SetSatelliteOrder():
                passes.set_order(cmd.satellites)
            case RecordPass():
                passes.record_pass(cmd.pass_id, cmd.on)
            case UpdateOrbit():
                passes.update_orbit()
    except ValueError as exc:
        raise EngineError("invalid", str(exc)) from exc
    except OSError as exc:
        raise EngineError("invalid", f"It could not be saved: {exc.strerror}") from exc


def _logged(run: Callable[..., T], *args: Any) -> T:
    """Run a command, and log an error that nobody expected, also if nobody waits any more."""
    try:
        return run(*args)
    except EngineError:
        raise
    except Exception:
        log.exception("command failed")
        raise


def _request_id(text: str) -> int | None:
    """The id of a message that failed validation, if it has a usable one."""
    try:
        value = json.loads(text)["id"]
    except (ValueError, TypeError, KeyError, RecursionError):
        return None
    return value if type(value) is int else None


async def _answer(
    engine: Engine,
    passes: PassService | None,
    meteor: MeteorService | None,
    text: str,
    client: ClientChannel,
) -> dict[str, Any] | None:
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
    if isinstance(cmd, ClearScan):
        if engine.scanner is not None:
            engine.scanner.clear()
        return reply
    try:
        if isinstance(cmd, SstvCommand):
            work = asyncio.to_thread(_logged, _run_sstv_command, engine.sstv, cmd)
            await asyncio.wait_for(work, _COMMAND_TIMEOUT_S)
        elif isinstance(cmd, MeteorCommand):
            work = asyncio.to_thread(_logged, _run_meteor_command, meteor, cmd)
            await asyncio.wait_for(work, _COMMAND_TIMEOUT_S)
        elif isinstance(cmd, PacketCommand):
            work = asyncio.to_thread(_logged, _run_packet_command, engine.packets, cmd)
            await asyncio.wait_for(work, _COMMAND_TIMEOUT_S)
        elif isinstance(cmd, SetClips):
            work = asyncio.to_thread(_logged, _set_clips, engine.echoes, cmd.settings)
            await asyncio.wait_for(work, _COMMAND_TIMEOUT_S)
        elif isinstance(cmd, SetSensor):
            work = asyncio.to_thread(_logged, _set_sensor, engine.sensors, cmd)
            await asyncio.wait_for(work, _COMMAND_TIMEOUT_S)
        elif isinstance(cmd, PassCommand):
            work = asyncio.to_thread(_logged, _run_pass_command, passes, cmd)
            await asyncio.wait_for(work, _COMMAND_TIMEOUT_S)
        else:
            future = asyncio.wrap_future(_logged(_dispatch, engine, cmd))
            await asyncio.wait_for(future, _COMMAND_TIMEOUT_S)
    except EngineError as exc:
        reply |= {"ok": False, "error": {"code": exc.code, "message": exc.message}}
    except TimeoutError:
        message = "the radio did not respond in time"
        reply |= {"ok": False, "error": {"code": "timeout", "message": message}}
    except Exception as exc:  # already logged, by the engine or by _logged()
        reply |= {"ok": False, "error": {"code": "internal", "message": str(exc)}}
    return reply


def create_app(
    engine: Engine,
    hub: Hub,
    *,
    bind_host: str = "127.0.0.1",
    extra_hosts: Iterable[str] = (),
    static_dir: Path = STATIC_DIR,
    passes: PassService | None = None,
    meteor: MeteorService | None = None,
    on_ready: Callable[[], None] | None = None,
) -> FastAPI:
    """Build the application. It launches the services it is given, and closes them at the end."""

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        engine.launch()
        if on_ready is not None:
            on_ready()
        if passes is not None:
            passes.launch()
        if meteor is not None:
            meteor.launch()
        try:
            yield
        finally:
            if meteor is not None:
                await asyncio.to_thread(meteor.close)
            if passes is not None:
                await asyncio.to_thread(passes.close)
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
                reply = await _answer(engine, passes, meteor, text, client)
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

    _add_recordings_api(app, engine, meteor)
    if engine.sstv is not None:
        _add_sstv_api(app, engine.sstv)
    if engine.echoes is not None:
        _add_echo_api(app, engine.echoes)
    if engine.sensors is not None:
        _add_sensor_api(app, engine.sensors)
    if meteor is not None:
        _add_meteor_api(app, meteor, static_dir)

    if (static_dir / "index.html").is_file():
        app.mount("/", _Frontend(directory=static_dir, html=True))
    else:

        @app.get("/")
        async def not_built() -> HTMLResponse:
            return HTMLResponse(_NOT_BUILT, status_code=503)

    return app
