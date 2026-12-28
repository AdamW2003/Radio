"""A stand-in for rtl_433, for tests: the same command line and output, but nothing is decoded.

It imitates version 25.12 as the package of Ubuntu 26.04 behaves: it says its version on standard
error and lists its decoders on standard output, reads samples from standard input until they end,
and prints each message in a line of its own right away. How it behaves is read from a file next to
it, because radiokit doesn't pass its own environment on.

The messages are what the real one makes of :func:`radiokit.sources.simulated.sensors.sensors`.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any

THERMOMETER = {
    "time": "@1.000004s", "protocol": 19, "model": "Nexus-TH", "id": 90, "channel": 1,
    "battery_ok": 1, "temperature_C": 18.5, "humidity": 60, "mod": "ASK", "freq": 433.921,
    "rssi": -25.6, "snr": 23.7, "noise": -49.3,
}  # fmt: skip
WEAK_BATTERY = THERMOMETER | {
    "id": 195, "channel": 2, "battery_ok": 0, "temperature_C": 4.2, "humidity": 81, "freq": 433.896,
}  # fmt: skip
TYRE = {
    "time": "@3.000008s", "protocol": 89, "model": "Ford", "type": "TPMS", "id": "f0000001",
    "pressure_PSI": 34.75, "temperature_C": 21.0, "moving": 1, "learn": 0, "code": "8b4d46",
    "unknown": "00", "unknown_3": "2", "mic": "CHECKSUM", "mod": "FSK", "freq1": 433.941,
    "freq2": 433.887, "rssi": -20.1, "snr": 29.9, "noise": -50.0,
}  # fmt: skip
FLAT_TYRE = TYRE | {"id": "f0000002", "pressure_PSI": 24.75, "temperature_C": 19.0}
KEY = {"time": "@1.0s", "protocol": 93, "model": "Ford-CarRemote", "id": 7, "code": "deadbeef"}

#: When the simulated sensors transmit: first, and then every so many seconds.
TRAFFIC: list[tuple[float, float, dict[str, Any]]] = [
    (1.8, 20.0, THERMOMETER),
    (6.8, 20.0, WEAK_BATTERY),
    (3.1, 10.0, TYRE),
    (4.6, 10.0, FLAT_TYRE),
]

#: Some of the real list. The star marks those that aren't used unless asked for.
DECODERS = """\
\t\t= Supported device protocols =
    [01]  Silvercrest Remote Control
    [19]  Nexus, FreeTec NC-7345, NX-3980, Solight TE82S, TFA 30.3209 temperature/humidity sensor
    [30]  Generic Remote SC226x EV1527
    [64]* Honda Car Key
    [89]  Ford TPMS
    [93]  Ford Car Key

* Disabled by default, use -R n or a conf file to enable
"""


def install(folder: Path, **behavior: Any) -> str:
    """Make an ``rtl_433`` in a folder. Returns its path.

    ``traffic``: (first, every, message) with seconds of signal; a text is printed as it is.
    ``crash_after``, ``hang_after``, ``flood_after``: seconds of signal. ``stubborn``: ignore
    SIGTERM. ``decoders``: other help. ``keep``: store the samples in ``samples.cs16``.
    """
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / "rtl_433"
    program.write_text(
        f"#!{sys.executable}\nimport sys\nsys.path.insert(0, {str(Path(__file__).parent)!r})\n"
        f"import fake_rtl433\nsys.exit(fake_rtl433.main())\n"
    )
    program.chmod(0o755)
    (folder / "rtl_433.json").write_text(json.dumps(behavior))
    for name in ("rtl_433.calls", "samples.cs16"):
        (folder / name).unlink(missing_ok=True)
    return str(program)


def calls(program: str) -> list[dict[str, Any]]:
    """What it was started for: ``args``, ``env``, ``cwd`` and ``settings`` of each time."""
    log = Path(program).with_name("rtl_433.calls")
    found = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return [c for c in found if "-r" in c["args"]]


def main() -> int:
    here = Path(sys.argv[0]).parent
    behavior = json.loads((here / "rtl_433.json").read_text())
    args = sys.argv[1:]
    settings = Path(args[args.index("-c") + 1]).read_text() if "-c" in args else None
    call = {"args": args, "env": dict(os.environ), "cwd": str(Path.cwd()), "settings": settings}
    with (here / "rtl_433.calls").open("a") as log:
        log.write(json.dumps({**call, "pid": os.getpid()}) + "\n")
    print("rtl_433 version 25.12 (2025-12-12) inputs file rtl_tcp RTL-SDR SoapySDR",
          file=sys.stderr, flush=True)  # fmt: skip
    if "-V" in args:
        return 0
    if args[-2:] == ["-R", "help"]:
        print(behavior.get("decoders", DECODERS))
        return 0
    if behavior.get("stubborn"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    assert args[args.index("-r") + 1] == "cs16:-"
    rate = int(args[args.index("-s") + 1])
    traffic = behavior.get("traffic", TRAFFIC)
    keep = (here / "samples.cs16").open("ab") if behavior.get("keep") else None
    received = 0
    while data := os.read(0, 65_536):
        before, received = received / 4 / rate, received + len(data)
        now = received / 4 / rate
        if keep:
            keep.write(data)
            keep.flush()
        for first, every, message in traffic:
            if now >= first and (now - first) // every > (before - first) // every:
                line = message if isinstance(message, str) else json.dumps(message)
                print(line, flush=True)
        if now > behavior.get("flood_after", float("inf")):
            for _ in range(200):
                os.write(1, b"x" * 65_536)
            behavior.pop("flood_after")
            print(flush=True)
        if now > behavior.get("crash_after", float("inf")):
            print("Segmentation fault, or so", file=sys.stderr)
            return 3
        if now > behavior.get("hang_after", float("inf")):
            time.sleep(600)
    return 0
