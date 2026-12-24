"""Make the data for the aircraft map: airports, places, lakes, airlines and countries.

    uv run python scripts/make_aviation.py

Sources, all in the public domain:

- OurAirports (https://ourairports.com/data/): airports and runways
- Natural Earth 1:10m, version 5.1.2: cities and lakes
- Wikidata (https://www.wikidata.org, CC0): airlines by the three letters of their callsigns

The files are downloaded (30 MB), or taken from --from DIR, and nothing is sent but these requests.
The browser never loads anything from there: the result is part of the page. The first two are
maintained by volunteers, so names can be wrong or out of date.

The result, with positions in whole ten-thousandths of a degree::

    {"sources": [...], "scale": 10000,
     "airports": [[code, iata, name, lat, lon, elevation_ft, large, [runway...]], ...]
                 a runway is [name, dlat, dlon, name, dlat, dlon]: its two ends, as seen
                 from the position of the airport
     "cities": [[name, lat, lon, rank], ...]   most important (0) first
     "lakes": [[lon, lat, dlon, dlat, ...], ...]   as in map.json, in hundredths
     "airlines": {"BAW": "British Airways", ...}}
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any

from make_map import SCALE as LAKE_SCALE
from make_map import URL as NATURAL_EARTH
from make_map import encode, extent, simplify

AIRPORTS = "https://davidmegginson.github.io/ourairports-data/"
WIKIDATA = "https://query.wikidata.org/sparql"
QUERY = """SELECT ?icao ?name ?links ?end WHERE {
  ?item wdt:P230 ?icao ; wikibase:sitelinks ?links ; rdfs:label ?name .
  FILTER(LANG(?name) = "en")
  OPTIONAL { ?item wdt:P576 ?end }
}"""
OUTPUT = Path(__file__).parents[1] / "frontend" / "src" / "assets" / "aviation.json"
MAX_BYTES = 1_000_000
SCALE = 10_000
#: Rank of the least important cities.
LAST_CITY = 8
LAKE_TOLERANCE = 0.02
MIN_LAKE = 0.12


def fetch(name: str, folder: Path | None) -> str:
    """One of the files, by the name it has in ``--from``."""
    if folder is not None:
        return (folder / name).read_text("utf-8")
    if name == "airlines2.csv":
        url = WIKIDATA + "?" + urllib.parse.urlencode({"query": QUERY})
    else:
        url = (AIRPORTS if name.endswith(".csv") else NATURAL_EARTH) + name
    headers = {"User-Agent": "make-aviation-data/1.0", "Accept": "text/csv, */*"}
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=90) as r:
        text: str = r.read().decode("utf-8")
        return text


def rows(name: str, folder: Path | None) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(fetch(name, folder))))


def features(name: str, folder: Path | None) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = json.loads(fetch(name, folder))["features"]
    return found


def whole(degrees: str | float) -> int:
    return round(float(degrees) * SCALE)


def airports(folder: Path | None) -> list[list[Any]]:
    """Large and medium ones, which are those with airliners and air forces."""
    runways = defaultdict(list)
    for r in rows("runways.csv", folder):
        if r["closed"] != "1":
            runways[r["airport_ref"]].append(r)
    out = []
    for a in rows("airports.csv", folder):
        if a["type"] not in ("large_airport", "medium_airport"):
            continue
        name = re.sub(r"\s+(International\s+)?Airport$", "", a["name"].strip())
        elevation = round(float(a["elevation_ft"])) if a["elevation_ft"] else None
        place = [whole(a["latitude_deg"]), whole(a["longitude_deg"])]
        large = int(a["type"] == "large_airport")
        strips = []
        for r in runways[a["id"]]:
            strip: list[Any] = []
            for end in ("le", "he"):
                lat, lon = r[f"{end}_latitude_deg"], r[f"{end}_longitude_deg"]
                if r[f"{end}_ident"] and lat and lon:
                    strip += [r[f"{end}_ident"], whole(lat) - place[0], whole(lon) - place[1]]
            if len(strip) == 6:
                strips.append(strip)
        code = a["icao_code"] or a["ident"]
        out.append([code, a["iata_code"], name, *place, elevation, large, strips])
    return sorted(out, key=lambda x: (-x[6], x[0]))


def cities(folder: Path | None) -> list[list[Any]]:
    out = []
    for f in features("ne_10m_populated_places_simple.geojson", folder):
        p = f["properties"]
        if p["scalerank"] <= LAST_CITY:
            place = whole(p["latitude"]), whole(p["longitude"])
            out.append((p["scalerank"], -p["pop_max"], p["name"], *place))
    return [[name, lat, lon, rank] for rank, _, name, lat, lon in sorted(out)]


def lakes(folder: Path | None) -> list[list[int]]:
    out = []
    for f in features("ne_10m_lakes.geojson", folder):
        g = f["geometry"]
        for polygon in [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]:
            line = [(p[0], p[1]) for p in polygon[0]]
            if extent(line) >= MIN_LAKE:
                out.append(encode(simplify(line, LAKE_TOLERANCE)))
    return [x for x in out if len(x) >= 6]


def airlines(folder: Path | None) -> dict[str, str]:
    """Those that still exist. Of several with the same letters, the best known one."""
    best: dict[str, tuple[int, str]] = {}
    for r in rows("airlines2.csv", folder):
        if r["end"] or not re.fullmatch(r"[A-Z]{3}", r["icao"]):
            continue
        entry = (int(r["links"]), r["name"])
        best[r["icao"]] = max(best.get(r["icao"], entry), entry)
    return {code: best[code][1] for code in sorted(best)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Make the data for the aircraft map.")
    parser.add_argument("--from", dest="folder", type=Path, help="folder with the files")
    folder = parser.parse_args().folder
    result = {
        "sources": ["OurAirports", "Natural Earth 1:10m v5.1.2", "Wikidata"],
        "scale": SCALE,
        "airports": airports(folder),
        "cities": cities(folder),
        "lakes": lakes(folder),
        "lake_scale": LAKE_SCALE,
        "airlines": airlines(folder),
    }
    for key in ("airports", "cities", "lakes", "airlines"):
        part = result[key]
        size = len(json.dumps(part, separators=(",", ":"), ensure_ascii=False).encode())
        print(f"{key}: {len(part)}, {size} bytes")  # type: ignore[arg-type]
    text = json.dumps(result, separators=(",", ":"), ensure_ascii=False)
    if len(text.encode()) > MAX_BYTES:
        raise SystemExit(f"{len(text.encode())} bytes is too much")
    OUTPUT.write_text(text + "\n", "utf-8")
    print(f"{OUTPUT}: {len(text.encode())} bytes")


if __name__ == "__main__":
    main()
