"""WebSocket messages.

**Text frames** are JSON. The browser sends :data:`Command` objects, each with an ``id``, and
gets ``{"type": "reply", "id": …, "ok": …}`` back. The server also pushes ``hello`` (once),
``state`` (on every change) and ``stats`` (twice a second).

**Binary frames** from the server start with a type byte. Everything is little-endian.

Waterfall row (type 1), a 48-byte header followed by ``nfft`` bytes::

    offset  type  field
    0       u8    frame type = 1
    1       u8    protocol version = 1
    2       u16   epoch (mod 65536): changes when a source is (re)started
    4       u32   sequence number (mod 2**32); a jump means rows were skipped
    8       f64   center frequency, Hz
    16      f64   sample rate, Hz
    24      f32   dB value of byte 0
    28      f32   dB value of byte 255
    32      u32   nfft
    36      12 B  reserved, zero
    48      u8[]  power per bin, ascending frequency; bin k is centered at
                  center + (k - nfft/2) * sample_rate / nfft

The dB range on the wire is wide and fixed. Brightness and contrast are applied in the browser,
so changing them also affects the rows already on screen.

The browser acknowledges rows with ``{"cmd": "ack", "seq": …}``; see :mod:`radiokit.server.hub`.
"""

from __future__ import annotations

import struct
from typing import Annotated, Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from radiokit.device import TUNER_FREQ_RANGE
from radiokit.dsp.types import Float64Array
from radiokit.server.config import SourceConfig, SpectrumSettings

__all__ = [
    "PROTOCOL_VERSION",
    "ROW_HEADER",
    "WIRE_DB_MAX",
    "WIRE_DB_MIN",
    "Ack",
    "Command",
    "SetSpectrum",
    "Start",
    "Stop",
    "Tune",
    "encode_row",
    "parse_command",
]

PROTOCOL_VERSION = 1
FRAME_ROW = 1
ROW_HEADER = struct.Struct("<BBHIddffI12x")

#: Range covered by the 8-bit rows: 0.55 dB per step, from below the noise floor of the
#: largest FFT to above a clipped full-scale signal.
WIRE_DB_MIN = -130.0
WIRE_DB_MAX = 10.0


def encode_row(
    power_db: Float64Array, seq: int, center_freq: float, sample_rate: float, epoch: int
) -> bytes:
    """Quantize one waterfall row and add its header."""
    scale = 255.0 / (WIRE_DB_MAX - WIRE_DB_MIN)
    q = np.rint((power_db - WIRE_DB_MIN) * scale).clip(0, 255).astype(np.uint8)
    header = ROW_HEADER.pack(
        FRAME_ROW,
        PROTOCOL_VERSION,
        epoch & 0xFFFF,
        seq & 0xFFFFFFFF,
        center_freq,
        sample_rate,
        WIRE_DB_MIN,
        WIRE_DB_MAX,
        q.size,
    )
    return header + q.tobytes()


class _Message(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class _Request(_Message):
    id: int = Field(ge=0, le=2**53)


class Start(_Request):
    """Open a source, replacing the current one."""

    cmd: Literal["start"]
    source: SourceConfig


class Stop(_Request):
    """Close the source."""

    cmd: Literal["stop"]


class Tune(_Request):
    """Move the hardware center frequency."""

    cmd: Literal["tune"]
    center_freq: float = Field(ge=0, le=TUNER_FREQ_RANGE[1])


class SetSpectrum(_Request):
    """Change FFT size and waterfall speed."""

    cmd: Literal["spectrum"]
    settings: SpectrumSettings


class Ack(_Message):
    """The browser has received rows up to ``seq``. Not answered."""

    cmd: Literal["ack"]
    seq: int = Field(ge=0, le=0xFFFFFFFF)


Command = Annotated[Start | Stop | Tune | SetSpectrum | Ack, Field(discriminator="cmd")]
_commands: TypeAdapter[Any] = TypeAdapter(Command)


def parse_command(text: str) -> Start | Stop | Tune | SetSpectrum | Ack:
    """Validate one incoming JSON message.

    Raises:
        pydantic.ValidationError: For anything that isn't exactly a known command.
    """
    cmd: Start | Stop | Tune | SetSpectrum | Ack = _commands.validate_json(text)
    return cmd
