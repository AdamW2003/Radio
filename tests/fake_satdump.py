"""A stand-in for SatDump, for tests: the same command line and files, but nothing is decoded.

It imitates version 1.2.2 and the coming version 2, as read in their source code, with what is odd
about them: help that ends with an error, and an exit code of 0 whatever happens. How it behaves is
read from a file next to it, because radiokit doesn't pass its own environment on.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import struct
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

WIDTH = 1568
STRIP_S = 8 / 6.5


def install(folder: Path, **behavior: Any) -> str:
    """Make a ``satdump`` in a folder. Returns its path.

    ``version``: 1 or 2. ``rate``: at which there are images. ``result``: "images", "nothing",
    "fail" (after making images), "hang" or "no pipeline". ``strips``, ``start``: of the images.
    ``scene``: show land and sea as seen from the orbit in the recording, by an instrument that is
    tilted like this (``{"roll": 0.5}``), although the results say that it isn't.
    """
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / "satdump"
    program.write_text(
        f"#!{sys.executable}\nimport sys\nsys.path.insert(0, {str(Path(__file__).parent)!r})\n"
        f"import fake_satdump\nsys.exit(fake_satdump.main())\n"
    )
    program.chmod(0o755)
    (folder / "satdump.json").write_text(json.dumps(behavior))
    (folder / "calls.jsonl").unlink(missing_ok=True)
    return str(program)


def calls(program: str) -> list[dict[str, Any]]:
    """What it was asked to do: ``args`` and ``env`` of each call."""
    log = Path(program).with_name("calls.jsonl")
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def to_cbor(value: Any) -> bytes:
    """As the library does that SatDump uses (nlohmann::json)."""

    def head(major: int, n: int) -> bytes:
        if n < 24:
            return bytes([major << 5 | n])
        size = next(i for i in range(4) if n < 1 << (8 << i))
        return bytes([major << 5 | 24 + size]) + n.to_bytes(1 << size)

    match value:
        case None:
            return b"\xf6"
        case bool():
            return b"\xf5" if value else b"\xf4"
        case int():
            return head(0, value) if value >= 0 else head(1, -1 - value)
        case float():
            short = struct.pack(">f", value)
            exact = struct.unpack(">f", short)[0] == value
            return b"\xfa" + short if exact else b"\xfb" + struct.pack(">d", value)
        case str():
            return head(3, len(value.encode())) + value.encode()
        case list():
            return head(4, len(value)) + b"".join(map(to_cbor, value))
        case dict():
            items = (to_cbor(k) + to_cbor(v) for k, v in value.items())
            return head(5, len(value)) + b"".join(items)
    raise TypeError(type(value))


def _say(text: str) -> None:
    print(f"[00:00:00 - 25/12/2026] \x1b[32m(I) {text}\x1b[m", flush=True)


def _scene(source: Path, times: list[float], tilt: dict[str, float]) -> Any:
    import meteor_scene
    from radiokit.server.orbit import Orbit
    from radiokit.server.swath import Geometry, Swath

    meta = json.loads(source.with_suffix(".sigmf-meta").read_text())["global"]
    orbit = Orbit.parse(meta["radiokit:orbit"], meta["radiokit:pass"]["catalog_number"])
    return meteor_scene.render(Swath(orbit, times, 8 * len(times), Geometry(**tilt)))


def _picture(strips: int, channel: int) -> Any:
    y, x = np.mgrid[0 : strips * 8, 0:WIDTH]
    waves = np.sin(x / 90 + channel) * np.cos(y / 70 - x / 300)
    return (120 + 90 * waves + 20 * np.sin(x / 7) * np.sin(y / 9)).astype(np.uint8)


def _write(source: Path, output: Path, behavior: dict[str, Any]) -> None:
    from PIL import Image

    folder = output / "MSU-MR"
    folder.mkdir(parents=True)
    strips = behavior.get("strips", 40)
    start = dt.datetime.fromisoformat(behavior.get("start", "2026-12-25T08:56:00+00:00"))
    times = [start.timestamp() + i * STRIP_S for i in range(strips)]
    scene = _scene(source, times, behavior["scene"]) if "scene" in behavior else None
    times[3] = -1.0  # lost
    images, content = [], {}
    for channel in (1, 2, 4):
        if scene is None:
            content[channel] = _picture(strips, channel)
        else:  # each channel sees it a little brighter
            content[channel] = np.clip(scene * (0.8 + 0.15 * channel), 0, 255).astype(np.uint8)
        content[channel][24:32] = 0
        name = f"MSU-MR-{channel}.png"
        Image.fromarray(content[channel]).save(folder / name, compress_level=1)
        images.append({"file": name, "name": str(channel), "ifov_x": -1, "ifov_y": -1})
        if behavior["version"] == 1:
            images[-1]["timestamps"] = times
    product: dict[str, Any] = {"instrument": "msu_mr", "type": "image", "images": images}
    product["projection_cfg"] = {
        "type": "normal_single_line",
        "scan_angle": 110.1,
        "roll_offset": 0.0,
        "pitch_offset": 0,
        "timestamp_offset": 0,
    }
    if behavior["version"] == 2:
        product["projection_cfg"]["timestamps"] = times
    (folder / "product.cbor").write_bytes(to_cbor(product))
    color = np.dstack([content[2], content[2], content[1]])
    for name in ("", "_corrected", "_map"):
        path = folder / f"msu_mr_rgb_AVHRR_221_False_Color{name}.png"
        Image.fromarray(color).save(path, compress_level=1)
    about = {"satellite": behavior.get("satellite", "METEOR-M2-4"), "products": ["MSU-MR"]}
    (output / "dataset.json").write_text(json.dumps(about))
    (output / "large.soft").write_bytes(bytes(100_000))


def main() -> int:
    here = Path(sys.argv[0]).parent
    behavior = {"version": 1, "rate": 72, "result": "images"}
    behavior |= json.loads((here / "satdump.json").read_text())
    args = sys.argv[1:]
    with (here / "calls.jsonl").open("a") as log:
        log.write(
            json.dumps({"args": args, "env": dict(os.environ), "cwd": str(Path.cwd())}) + "\n"
        )
    if behavior["version"] == 2:
        if args == ["--help"]:
            print("SatDump v2.0.0-abc\n\nSUBCOMMANDS:\n  pipeline   Run a pipeline\n  legacy")
            return 0
        if args.pop(0) != "pipeline":
            return 106
        options = dict(a.removeprefix("--").split("=", 1) for a in args[4:])
    elif args == ["version"]:
        _say("This is SatDump v1.2.2")
        return 0
    elif len(args) < 4:
        _say("Usage : satdump [pipeline_id] [input_level] [input_file] [output_file_or_directory]")
        return 1
    else:
        options = dict(zip((a.removeprefix("--") for a in args[4::2]), args[5::2], strict=True))
    pipeline, level, source, output = args[0], args[1], Path(args[2]), Path(args[3])
    rates = {"meteor_m2-x_lrpt": 72, "meteor_m2-x_lrpt_80k": 80}
    if behavior["result"] == "no pipeline" or pipeline not in rates:
        _say(f"Pipeline {pipeline} does not exist!")
        return 0
    assert level == "baseband"
    assert source.is_file()
    assert int(options["samplerate"]) > 0
    for i in range(3):
        _say(f"Progress {i * 50}.000000%, SNR : 8.123456dB, Peak SNR: 9.0dB")
        time.sleep(behavior.get("pause_s", 0.0))
    if behavior["result"] == "hang":
        time.sleep(600)
    _say("Progress 80.000000%, Viterbi : SYNCED BER : 0.01, Deframer : SYNCED")
    if behavior["result"] == "nothing" or rates[pipeline] != behavior["rate"]:
        (output / "MSU-MR").mkdir(parents=True)
        (output / "MSU-MR" / "product.cbor").write_bytes(to_cbor({"images": None}))
    else:
        _write(source, output, behavior)
    if behavior["result"] == "fail":
        _say("Fatal error running pipeline : out of memory")
        return 1
    _say("Done! Goodbye")
    return 0
