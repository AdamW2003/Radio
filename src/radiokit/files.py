"""The user's folders for radiokit, and a safe way to write a small file."""

from __future__ import annotations

import os
from pathlib import Path

__all__ = ["cache_dir", "config_dir", "data_dir", "replace_file"]


def _folder(variable: str, default: str) -> Path:
    return Path(os.environ.get(variable, Path.home() / default)) / "radiokit"


def config_dir() -> Path:
    """Folder for radiokit's settings."""
    return _folder("XDG_CONFIG_HOME", ".config")


def cache_dir() -> Path:
    """Folder for data that can be downloaded again."""
    return _folder("XDG_CACHE_HOME", ".cache")


def data_dir() -> Path:
    """Folder for what radiokit has collected."""
    return _folder("XDG_DATA_HOME", ".local/share")


def replace_file(path: Path, text: str, *, private: bool = False) -> None:
    """Write a file so that there is always a complete one, the old or the new.

    Args:
        path: Its folder is made if necessary.
        text: What it contains from now on.
        private: Nobody but the user may read it.

    Raises:
        OSError: It could not be written. The old one is still there.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.unlink(missing_ok=True)  # it could have other permissions
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if private else 0o666)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    temporary.replace(path)
