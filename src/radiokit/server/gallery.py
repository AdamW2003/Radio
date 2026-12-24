"""The folder of received SSTV pictures.

As with recordings, the names a browser sends are only looked up, never made into paths.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import numpy as np

from radiokit.server.recordings import regular_files
from radiokit.sstv.picture import read_png_info, save_png
from radiokit.sstv.receiver import SstvImage

__all__ = ["Gallery"]


def _number(text: str | None) -> float | None:
    try:
        return float(text) if text is not None else None
    except ValueError:
        return None


class Gallery:
    """Saves, lists and deletes pictures (PNG) in one folder."""

    def __init__(self, folder: str | Path) -> None:
        self.folder = Path(folder).absolute()

    def save(self, image: SstvImage, time: dt.datetime, freq: float | None, source: str) -> str:
        """Save a picture and return its id.

        The name follows from time, frequency and mode of reception, so decoding the same
        recording again replaces the picture instead of adding another.
        """
        self.folder.mkdir(parents=True, exist_ok=True)
        where = f"{freq / 1e6:.10g}MHz_" if freq else ""
        name = f"{where}{image.mode.name}_{time.astimezone(dt.UTC):%Y%m%dT%H%M%SZ}.png"
        save_png(
            self.folder / name,
            np.array(image.rgb),
            time=time,
            mode=image.mode.label,
            frequency_hz=freq,
            source=source,
            lines=image.lines,
            complete=int(image.complete),
        )
        return name

    def list(self) -> list[dict[str, Any]]:
        """Describe all pictures, newest first."""
        found = []
        for e in regular_files(self.folder, (".png",)):
            try:
                info = read_png_info(e.path)
                modified = e.stat(follow_symlinks=False).st_mtime
            except (OSError, ValueError):
                continue
            changed = dt.datetime.fromtimestamp(modified, dt.UTC).isoformat(timespec="seconds")
            found.append(
                {
                    "id": e.name,
                    "time": info.get("time", changed),
                    "mode": info.get("mode"),
                    "freq": _number(info.get("frequency_hz")),
                    "source": info.get("source"),
                    "width": int(info["width"]),
                    "height": int(info["height"]),
                    "lines": _number(info.get("lines")),
                    "complete": info.get("complete") == "1",
                }
            )
        return sorted(found, key=lambda p: (str(p["time"]), str(p["id"])), reverse=True)

    def file(self, picture_id: str) -> Path:
        """Path of a picture.

        Raises:
            FileNotFoundError: Unknown id.
        """
        for e in regular_files(self.folder, (".png",)):
            if e.name == picture_id:
                return Path(e.path)
        raise FileNotFoundError("this picture no longer exists")

    def delete(self, picture_id: str) -> None:
        """Delete a picture for good."""
        self.file(picture_id).unlink()
