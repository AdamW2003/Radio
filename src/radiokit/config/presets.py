"""Load named presets from the built-in TOML plus optional user files.

Search order (later overrides earlier, per preset name):

1. Built-in ``radiokit/config/presets.toml``
2. ``$XDG_CONFIG_HOME/radiokit/presets.toml`` (default ``~/.config/radiokit/presets.toml``)
3. The file named by ``$RADIOKIT_PRESETS``
"""

from __future__ import annotations

import os
import tomllib
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any

from radiokit.config.models import Preset

__all__ = ["get_preset", "load_presets", "preset_paths"]


def preset_paths() -> list[Path]:
    """User preset files that will be read (whether or not they exist)."""
    xdg = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    paths = [xdg / "radiokit" / "presets.toml"]
    env = os.environ.get("RADIOKIT_PRESETS")
    if env:
        paths.append(Path(env))
    return paths


def _parse(data: dict[str, Any], origin: str) -> dict[str, Preset]:
    out: dict[str, Preset] = {}
    for name, body in data.items():
        if not isinstance(body, dict):
            raise ValueError(f"{origin}: [{name}] must be a table")
        try:
            out[name] = Preset(name=name, **body)
        except Exception as exc:
            raise ValueError(f"{origin}: invalid preset [{name}]: {exc}") from exc
    return out


@cache
def _builtin() -> dict[str, Preset]:
    text = resources.files("radiokit.config").joinpath("presets.toml").read_text("utf-8")
    return _parse(tomllib.loads(text), "built-in presets.toml")


def load_presets(extra_files: list[Path] | None = None) -> dict[str, Preset]:
    """All presets by name: built-ins overlaid with user files."""
    presets = dict(_builtin())
    for path in [*preset_paths(), *(extra_files or [])]:
        if path.is_file():
            with path.open("rb") as fh:
                presets.update(_parse(tomllib.load(fh), str(path)))
    return presets


def get_preset(name: str) -> Preset:
    """Look up a preset by name.

    Raises:
        KeyError: With the list of available names.
    """
    presets = load_presets()
    try:
        return presets[name]
    except KeyError:
        raise KeyError(
            f"unknown preset {name!r}; available: {', '.join(sorted(presets))}"
        ) from None
