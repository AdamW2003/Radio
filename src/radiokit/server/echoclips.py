"""The sound of the latest echoes, and saving clips of it if the user wants that.

The latest sounds are only in memory. Saving is off until the user switches it on. It keeps to a
limit, and stops there: nothing is ever deleted.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from radiokit.meteors.clips import ClipFolder, ClipsFullError
from radiokit.meteors.transmitters import user_transmitters_path
from radiokit.server.config import SourceKind

__all__ = ["ClipSettings", "EchoClips"]

log = logging.getLogger(__name__)

#: Memory for sounds that aren't saved: some 300 short ones.
_MEMORY_BYTES = 30_000_000


class ClipSettings(BaseModel):
    """What the user has chosen, as stored on disk."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    on: bool = False
    limit_mb: int = Field(default=500, ge=10, le=100_000)


class EchoClips:
    """Keeps and saves the sounds of echoes.

    Args:
        folder: For clips of what was received. Those of simulated echoes go into a folder in it.
        settings_file: Where the choice is stored.
    """

    def __init__(self, folder: Path, settings_file: Path | None = None) -> None:
        self._file = settings_file or user_transmitters_path().with_name("meteor-clips.json")
        self._folders: dict[SourceKind, ClipFolder] = {
            "rtlsdr": ClipFolder(folder),
            "simulated": ClipFolder(folder / "simulated"),
        }
        self._lock = threading.Lock()
        self._sounds: dict[int, bytes] = {}  # WAV files by the id of the echo, the oldest first
        self._problem: str | None = None
        self.settings = self._load()

    def _load(self) -> ClipSettings:
        try:
            return ClipSettings.model_validate_json(self._file.read_text("utf-8"))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            log.warning("%s can't be used, so no clips are saved: %s", self._file, exc)
        return ClipSettings()

    def configure(self, settings: ClipSettings) -> None:
        """Change what is saved from now on.

        Raises:
            OSError: The choice could not be stored.
        """
        self._file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._file.with_suffix(".tmp")
        temporary.write_text(settings.model_dump_json(indent=2) + "\n", "utf-8")
        temporary.replace(self._file)
        with self._lock:
            for folder in self._folders.values():
                folder.look()
            self.settings = settings
            self._problem = None

    def forget(self) -> None:
        """Other echoes follow, whose ids may be the same."""
        with self._lock:
            self._sounds.clear()

    def keep(
        self, echo_id: int, source: SourceKind, time: float, freq: float, wav: bytes, save: bool
    ) -> None:
        """Remember a sound, and save it if ``save`` and the user want that."""
        with self._lock:
            self._sounds[echo_id] = wav
            total = sum(map(len, self._sounds.values()))
            while total > _MEMORY_BYTES:
                total -= len(self._sounds.pop(next(iter(self._sounds))))
            if not (save and self.settings.on):
                return
            try:
                self._folders[source].save(time, freq, wav, self.settings.limit_mb * 1_000_000)
                self._problem = None
            except ClipsFullError as exc:
                self._problem = f"Clips aren't being saved: {exc}. Nothing is deleted by itself."
            except OSError as exc:
                self._problem = f"Clips aren't being saved: {exc.strerror}."

    def has(self, echo_id: int, source: SourceKind, time: float, freq: float) -> bool:
        """Whether the sound of an echo can be heard again."""
        return echo_id in self._sounds or self._folders[source].path(time, freq) is not None

    def get(self, echo_id: int, source: SourceKind, time: float, freq: float) -> bytes | None:
        """The WAV file of an echo."""
        with self._lock:
            if echo_id in self._sounds:
                return self._sounds[echo_id]
            path = self._folders[source].path(time, freq)
        try:
            return path.read_bytes() if path else None
        except OSError:  # the user has deleted it
            return None

    def state(self, source: SourceKind) -> dict[str, Any]:
        """For browsers."""
        folder = self._folders[source]
        return {
            **self.settings.model_dump(),
            "count": folder.count,
            "used_mb": round(folder.used_bytes / 1e6, 1),
            "folder": str(folder.folder.resolve()),
            "problem": self._problem if self.settings.on else None,
        }
