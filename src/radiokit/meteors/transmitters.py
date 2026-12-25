"""The transmitters radiokit knows, from ``config/meteors.toml`` and the user's own file."""

from __future__ import annotations

import datetime as dt
import os
import tomllib
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from radiokit.config.models import Freq
from radiokit.device import TUNER_FREQ_RANGE

__all__ = [
    "Transmitter",
    "TransmitterKind",
    "built_in_transmitters",
    "load_transmitters",
    "user_transmitters_path",
]

TransmitterKind = Literal["carrier", "fm"]


class Transmitter(BaseModel):
    """A distant transmitter. Only its frequency and kind are needed for detection.

    Attributes:
        beam: The azimuths between which it radiates, clockwise, or ``None`` for all directions.
        own: Whether it comes from the user's file.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    id: str = Field(pattern=r"^[a-z0-9-]+$", max_length=40)
    name: str = Field(min_length=1, max_length=80)
    freq: Freq = Field(ge=TUNER_FREQ_RANGE[0], le=TUNER_FREQ_RANGE[1])
    kind: TransmitterKind = "carrier"
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    region: str = ""
    beam: tuple[float, float] | None = None
    coverage: str = ""
    notes: str = ""
    on_air: bool = True
    source: str = ""
    checked: dt.date | None = None
    own: bool = False

    @field_validator("beam")
    @classmethod
    def _check_beam(cls, beam: tuple[float, float] | None) -> tuple[float, float] | None:
        if beam is not None and not all(0 <= a <= 360 for a in beam):
            raise ValueError("azimuths are between 0 and 360 degrees")
        return beam

    @property
    def position(self) -> tuple[float, float] | None:
        """Latitude and longitude, if both are known."""
        if self.latitude is None or self.longitude is None:
            return None
        return self.latitude, self.longitude


def user_transmitters_path() -> Path:
    """Where users write their own transmitters."""
    folder = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return folder / "radiokit" / "meteors.toml"


def _parse(data: dict[str, Any], origin: str, own: bool) -> dict[str, Transmitter]:
    found: dict[str, Transmitter] = {}
    for key, body in data.items():
        if not isinstance(body, dict):
            raise ValueError(f"{origin}: [{key}] must be a table")
        try:
            found[key] = Transmitter(**{**body, "id": key, "own": own})
        except (TypeError, ValidationError) as exc:
            raise ValueError(f"{origin}: invalid transmitter [{key}]: {exc}") from exc
    return found


@cache
def built_in_transmitters() -> dict[str, Transmitter]:
    """The transmitters that come with radiokit."""
    text = resources.files("radiokit.config").joinpath("meteors.toml").read_text("utf-8")
    return _parse(tomllib.loads(text), "built-in meteors.toml", own=False)


def load_transmitters(own: bool = True) -> dict[str, Transmitter]:
    """All transmitters by id: the built-in ones, and with ``own`` those of the user.

    Raises:
        ValueError: If the user's file can't be read. The message says why.
    """
    transmitters = dict(built_in_transmitters())
    path = user_transmitters_path()
    if own and path.is_file():
        try:
            data = tomllib.loads(path.read_text("utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
            raise ValueError(f"{path}: {exc}") from exc
        transmitters.update(_parse(data, str(path), own=True))
    return transmitters
