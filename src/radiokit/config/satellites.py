"""The satellites radiokit knows, from ``radiokit/config/satellites.toml``."""

from __future__ import annotations

import tomllib
from functools import cache
from importlib import resources
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

__all__ = ["ISS", "Downlink", "Satellite", "load_satellites"]

#: Id of the space station, which the SSTV panel is about.
ISS = "iss"


class _Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Downlink(_Entry):
    """Something a satellite sends. ``bandwidth_hz`` is without Doppler shift."""

    id: str
    name: str
    type: Literal["sstv", "packet", "lrpt"]
    freq: float = Field(gt=0)
    bandwidth_hz: float = Field(gt=0)


class Satellite(_Entry):
    """One satellite. ``id`` is also part of the name of a file."""

    id: str = Field(pattern=r"^[a-z0-9-]+$")
    name: str
    catalog_number: int = Field(gt=0, le=999_999_999)
    notes: str = ""
    downlinks: tuple[Downlink, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if len({d.id for d in self.downlinks}) != len(self.downlinks):
            raise ValueError("two downlinks have the same id")
        return self

    def downlink(self, wanted: str | None = None) -> Downlink:
        """The downlink with this id, or the first one if there is none."""
        return next((d for d in self.downlinks if d.id == wanted), self.downlinks[0])


@cache
def load_satellites() -> dict[str, Satellite]:
    """All satellites by id, in the order of the file."""
    text = resources.files("radiokit.config").joinpath("satellites.toml").read_text("utf-8")
    return {key: Satellite(id=key, **body) for key, body in tomllib.loads(text).items()}
