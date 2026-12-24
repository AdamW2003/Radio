"""Save received pictures as PNG files that say what they are."""

from __future__ import annotations

import datetime as dt
import io
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

__all__ = ["png_bytes", "read_png_info", "save_png"]

_PREFIX = "radiokit:"


def save_png(path: str | Path, rgb: NDArray[np.uint8], **info: Any) -> None:
    """Write an RGB picture. ``info`` is stored as PNG text; ``None`` values are left out.

    ``time`` (a datetime) also becomes the standard ``Creation Time``. The file appears under
    its name only when it is complete.
    """
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo

    text = PngInfo()
    text.add_text("Software", "radiokit")
    for key, value in info.items():
        if value is None:
            continue
        if isinstance(value, dt.datetime):
            value = value.astimezone(dt.UTC).isoformat(timespec="seconds")
            if key == "time":
                text.add_text("Creation Time", value)
        text.add_text(_PREFIX + key, str(value))
    path = Path(path)
    partial = path.with_name(path.name + ".part")
    Image.fromarray(rgb).save(partial, format="PNG", pnginfo=text)
    partial.replace(path)


def png_bytes(rgb: NDArray[np.uint8]) -> bytes:
    """An RGB picture as PNG data."""
    from PIL import Image

    out = io.BytesIO()
    Image.fromarray(rgb).save(out, format="PNG", compress_level=1)
    return out.getvalue()


def read_png_info(path: str | Path) -> dict[str, str]:
    """The ``info`` stored by :func:`save_png`, plus ``width`` and ``height``.

    Raises:
        OSError, ValueError: Not a readable PNG file.
    """
    from PIL import Image

    try:
        with Image.open(path, formats=["PNG"]) as image:
            text = getattr(image, "text", {})
            info = {k.removeprefix(_PREFIX): str(v) for k, v in text.items() if k[:9] == _PREFIX}
            return {**info, "width": str(image.width), "height": str(image.height)}
    except SyntaxError as exc:  # Pillow's word for a damaged PNG
        raise ValueError("damaged PNG file") from exc
