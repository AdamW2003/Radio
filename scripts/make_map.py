"""Make the map for the tabs of `radio ui` that have one: coastlines and country borders.

    uv run python scripts/make_map.py

Source: Natural Earth 1:10m, version 5.1.2, "Coastline" and "Admin 0 - Boundary Lines (land)".
Natural Earth is in the public domain: https://www.naturalearthdata.com/about/terms-of-use/

The files are downloaded (12 MB) from the project's repository on GitHub, or taken from --from DIR.
The browser never loads anything from there: the result is part of the page.

Lines are simplified (Douglas-Peucker), and the smallest islands left out. Coordinates are stored
as whole hundredths of a degree (about 1 km), each as the difference to the one before:

    {"source": ..., "scale": 100, "coast": [[lon, lat, dlon, dlat, ...], ...], "borders": [...]}
"""

from __future__ import annotations

import argparse
import json
import math
import urllib.request
from collections import defaultdict
from pathlib import Path

URL = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/"
FILES = {
    "coast": "ne_10m_coastline.geojson",
    "borders": "ne_10m_admin_0_boundary_lines_land.geojson",
}
OUTPUT = Path(__file__).parents[1] / "frontend" / "src" / "assets" / "map.json"
MAX_BYTES = 500_000
SCALE = 100
#: Largest error allowed, and smallest island shown, in degrees of latitude.
TOLERANCE = {"coast": 0.022, "borders": 0.02}
MIN_ISLAND = 0.05
#: Antarctica takes much space and only satellites pass there, so south of this it is rougher.
SOUTH = -60
SOUTH_TOLERANCE = 0.12
SOUTH_MIN_ISLAND = 0.8

Point = tuple[float, float]


def load(name: str, folder: Path | None) -> list[list[Point]]:
    """All lines of a GeoJSON file as ``(longitude, latitude)``."""
    if folder is not None:
        text = (folder / name).read_text("utf-8")
    else:
        with urllib.request.urlopen(URL + name, timeout=60) as response:
            text = response.read().decode("utf-8")
    lines = []
    for feature in json.loads(text)["features"]:
        geometry = feature["geometry"]
        parts = geometry["coordinates"]
        for part in [parts] if geometry["type"] == "LineString" else parts:
            lines.append([(p[0], p[1]) for p in part])
    return lines


def join(lines: list[list[Point]]) -> list[list[Point]]:
    """Connect lines that meet end to end, where no third one does. Borders come in many pieces."""
    ends: dict[Point, list[int]] = defaultdict(list)
    for i, line in enumerate(lines):
        ends[line[0]].append(i)
        ends[line[-1]].append(i)
    left = dict(enumerate(lines))
    out = []
    while left:
        start, line = left.popitem()
        for _ in range(2):  # extend the end, turn around, extend the other end
            i = start
            while len(meeting := ends[line[-1]]) == 2:
                other = meeting[0] if meeting[1] == i else meeting[1]
                if other not in left:
                    break
                i, more = other, left.pop(other)
                line = line + (more if more[0] == line[-1] else more[::-1])[1:]
            line = line[::-1]
        out.append(line)
    return out


def simplify(line: list[Point], tolerance: float) -> list[Point]:
    """Douglas-Peucker, with distances as they are on the ground at that latitude."""
    keep = {0, len(line) - 1}
    todo = [(0, len(line) - 1)]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        shrink = math.cos(math.radians(line[a][1]))
        ax, ay = line[a][0] * shrink, line[a][1]
        dx, dy = line[b][0] * shrink - ax, line[b][1] - ay
        length = dx * dx + dy * dy
        worst, at = 0.0, a
        for i in range(a + 1, b):
            px, py = line[i][0] * shrink - ax, line[i][1] - ay
            t = min(1.0, max(0.0, (px * dx + py * dy) / length)) if length else 0.0
            d = math.hypot(px - t * dx, py - t * dy)
            if d > worst:
                worst, at = d, i
        if worst > tolerance:
            keep.add(at)
            todo += [(a, at), (at, b)]
    return [line[i] for i in sorted(keep)]


def extent(line: list[Point]) -> float:
    """Size of a line in degrees of latitude."""
    shrink = math.cos(math.radians(line[0][1]))
    lons, lats = [p[0] for p in line], [p[1] for p in line]
    return max((max(lons) - min(lons)) * shrink, max(lats) - min(lats))


def is_shown(line: list[Point]) -> bool:
    """Whether a coastline is large enough. Pieces of a longer one always are."""
    smallest = MIN_ISLAND if line[0][1] > SOUTH else SOUTH_MIN_ISLAND
    return line[0] != line[-1] or extent(line) >= smallest


def encode(line: list[Point]) -> list[int]:
    """Whole steps of ``1 / SCALE`` degrees, as differences."""
    out: list[int] = []
    x = y = 0
    for i, (lon, lat) in enumerate(line):
        nx, ny = round(lon * SCALE), round(lat * SCALE)
        if i == 0 or (nx, ny) != (x, y):
            out += [nx - x, ny - y]
            x, y = nx, ny
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Make the map for the browser interface.")
    parser.add_argument("--from", dest="folder", type=Path, help="folder with the GeoJSON files")
    folder = parser.parse_args().folder
    result: dict[str, object] = {
        "source": "Natural Earth 1:10m, v5.1.2, public domain; simplified by scripts/make_map.py",
        "scale": SCALE,
    }
    for kind, name in FILES.items():
        lines = load(name, folder)
        lines = [x for x in lines if is_shown(x)] if kind == "coast" else join(lines)
        encoded = [
            encode(simplify(x, TOLERANCE[kind] if x[0][1] > SOUTH else SOUTH_TOLERANCE))
            for x in lines
        ]
        result[kind] = [x for x in encoded if len(x) >= 4]
        print(f"{kind}: {len(encoded)} lines, {sum(len(x) for x in encoded) // 2} points")
    text = json.dumps(result, separators=(",", ":"))
    if len(text) > MAX_BYTES:
        raise SystemExit(f"{len(text)} bytes is too much: raise TOLERANCE or MIN_ISLAND")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(text + "\n", "utf-8")
    print(f"{OUTPUT}: {len(text)} bytes")


if __name__ == "__main__":
    main()
