"""WebSocket messages.

**Text frames** are JSON. The browser sends :data:`Command` objects, each with an ``id``, and
gets ``{"type": "reply", "id": …, "ok": …}`` back. The server also pushes ``hello`` (once),
``state``, ``sstv`` and ``passes`` (on every change), ``stats`` (twice a second), ``meter`` (ten
times a second), ``aircraft`` (at most once a second, when it has changed) and ``scan`` (at most
twice a second, when it has changed).

While the radio scans a band, ``state`` has ``scanning: true``. Its other settings then are those
that the radio goes back to: the frequency of the tuner changes several times a second.

The ``aircraft`` message is the whole picture of the traffic, not a change to the last one. Unknown
values are ``null``, never 0::

    status        "live": receiving at 1090 MHz; "paused": a space station pass has the radio;
                  "playback": the signal comes from a recording; "stopped"
    started_here  tracking was started by the ``track`` command, which can also end it
    source        "rtlsdr", "simulated" or "recording": where these aircraft were received
    messages      ADS-B messages received since the stream began
    time          when the picture was right, in seconds since 1970; it stands still unless
                  the status is "live" or "playback"
    aircraft      a list of
      icao                  address, six hex digits ("~" in front: not assigned by a country)
      callsign, latitude, longitude, altitude_ft (barometric), on_ground
      speed_kt, speed_type  "ground", or "true" or "indicated" airspeed
      track_deg, track_type "track" over the ground, or "heading" of the nose
      vertical_rate_fpm, signal_db (dBFS), messages
      seen_s, position_s    seconds from the last message and position to ``time``
      stale                 nothing heard for 15 s; after 60 s it leaves the list
      distance_km, bearing_deg   from the stored location
      trail                 up to 60 earlier positions, [latitude, longitude], oldest first

The ``scan`` message has everything known about the band scanned last. A *look* is a short
measurement at one part of the band. Nothing is known about the time between two looks, so
``heard`` out of ``looks`` is not the share of time that a channel is in use::

    status        "scanning"; "paused": a space station pass has the radio; "stopped"
    problem       why scanning ended by itself, or null
    source        "rtlsdr" or "simulated": where the results were received
    threshold_db  sensitivity: signals this far above the noise count
    time          when the results were right, in seconds since 1970; null without any
    interval_s    measured seconds from one look at a frequency to the next, or null
    looks         looks so far at the part of the band seen most often
    band          null before the first scan, or
      id, label, start_hz, stop_hz, mode, bandwidth_hz, step_hz
      continuous            the band fits into one look: it is watched without a pause
    channels      a list by frequency, of at most 300; the least heard are left out
      freq                  the carrier: what to tune to, Hz (not the name of an 8.33 kHz channel)
      looks, heard          how often it was looked at since the list began, and was heard
      level_db, peak_db     strongest bin in the latest look, and in any so far, dBFS
      first_s, last_s       seconds from when it was first and last heard to ``time``
      active                heard in the latest look
      always                heard in at least 95% of 20 or more looks
    spectrum      levels in dBFS at equal steps from start_hz to stop_hz, null where not seen yet
      now, peak             latest and strongest so far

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

Audio (type 2), sent after ``{"cmd": "audio", "on": true}``: a 16-byte header followed by
mono samples::

    0       u8    frame type = 2
    1       u8    protocol version = 1
    2       u16   epoch (mod 65536)
    4       u32   sequence number (mod 2**32)
    8       f32   sample rate, Hz
    12      u32   sample count
    16      f32[] samples, nominally -1..1

SSTV picture lines (type 3): a 16-byte header followed by ``count * width`` RGB triples::

    0       u8    frame type = 3
    1       u8    protocol version = 1
    2       u16   width
    4       u32   picture number, as in the ``sstv`` message
    8       u16   first line
    10      u16   line count
    12      4 B   reserved, zero
    16      u8[]  R, G, B, ...

A browser that connects in the middle of a picture gets what came before from
``GET /api/sstv/live``.

The dB range on the wire is wide and fixed. Brightness and contrast are applied in the browser,
so changing them also affects the rows already on screen.

The browser acknowledges rows with ``{"cmd": "ack", "seq": …}``; see :mod:`radiokit.server.hub`.
"""

from __future__ import annotations

import struct
from typing import Annotated, Any, Literal, Self

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from radiokit.device import TUNER_FREQ_RANGE
from radiokit.dsp.types import Float64Array, FloatArray
from radiokit.server.bands import ScanSettings
from radiokit.server.config import Location, SourceConfig, SpectrumSettings, SstvSettings
from radiokit.server.receiver import AUDIO_RATE, ReceiverSettings

__all__ = [
    "AUDIO_HEADER",
    "PROTOCOL_VERSION",
    "ROW_HEADER",
    "SSTV_HEADER",
    "WIRE_DB_MAX",
    "WIRE_DB_MIN",
    "Ack",
    "CancelDecoding",
    "Center",
    "ClearScan",
    "Command",
    "DecodeRecording",
    "EngineCommand",
    "Listen",
    "ListenToChannel",
    "PassCommand",
    "Playback",
    "Scan",
    "SetAutoRecord",
    "SetBiasTee",
    "SetGain",
    "SetLocation",
    "SetPpm",
    "SetReceiver",
    "SetSpectrum",
    "SetSstv",
    "SstvCommand",
    "Start",
    "StartRecording",
    "Stop",
    "StopRecording",
    "Track",
    "UpdateOrbit",
    "encode_audio",
    "encode_row",
    "encode_sstv_lines",
    "parse_command",
]

PROTOCOL_VERSION = 1
FRAME_ROW = 1
FRAME_AUDIO = 2
FRAME_SSTV = 3
ROW_HEADER = struct.Struct("<BBHIddffI12x")
AUDIO_HEADER = struct.Struct("<BBHIfI")
SSTV_HEADER = struct.Struct("<BBHIHH4x")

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


def encode_audio(samples: FloatArray, seq: int, epoch: int) -> bytes:
    """Add the header to a chunk of audio."""
    header = AUDIO_HEADER.pack(
        FRAME_AUDIO,
        PROTOCOL_VERSION,
        epoch & 0xFFFF,
        seq & 0xFFFFFFFF,
        AUDIO_RATE,
        samples.size,
    )
    return header + samples.astype("<f4", copy=False).tobytes()


def encode_sstv_lines(rgb: NDArray[np.uint8], number: int, first: int, count: int) -> bytes:
    """Cut lines out of a picture and add the header."""
    header = SSTV_HEADER.pack(
        FRAME_SSTV, PROTOCOL_VERSION, rgb.shape[1], number & 0xFFFFFFFF, first, count
    )
    return header + rgb[first : first + count].tobytes()


class _Message(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class _Request(_Message):
    id: int = Field(ge=0, le=2**53)


class Start(_Request):
    """Open a source, replacing the current one, optionally with new receiver settings."""

    cmd: Literal["start"]
    source: SourceConfig
    receiver: ReceiverSettings | None = None


class Stop(_Request):
    """Close the source."""

    cmd: Literal["stop"]


class Center(_Request):
    """Move the hardware center frequency."""

    cmd: Literal["center"]
    center_freq: float = Field(ge=0, le=TUNER_FREQ_RANGE[1])


class SetReceiver(_Request):
    """Change frequency, mode, bandwidth, squelch or de-emphasis.

    The hardware only moves if the channel is outside the captured band.
    """

    cmd: Literal["receiver"]
    settings: ReceiverSettings


class SetSpectrum(_Request):
    """Change FFT size and waterfall speed."""

    cmd: Literal["spectrum"]
    settings: SpectrumSettings


class SetGain(_Request):
    """Change the tuner gain (dB, or automatic)."""

    cmd: Literal["gain"]
    gain: float | Literal["auto"]


class SetPpm(_Request):
    """Change the frequency correction."""

    cmd: Literal["ppm"]
    ppm: int = Field(ge=-200, le=200)


class SetBiasTee(_Request):
    """Switch 4.5 V onto the antenna port. Needs ``confirmed`` to switch it on."""

    cmd: Literal["bias_tee"]
    on: bool
    confirmed: bool = False


class StartRecording(_Request):
    """Record IQ, audio or both to the recordings folder."""

    cmd: Literal["record"]
    iq: bool
    audio: bool

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not (self.iq or self.audio):
            raise ValueError("choose IQ, audio or both")
        return self


class StopRecording(_Request):
    """End the recording and complete its files."""

    cmd: Literal["stop_recording"]


class Playback(_Request):
    """Pause, resume or move within the recording being played."""

    cmd: Literal["playback"]
    paused: bool | None = None
    position_s: float | None = Field(default=None, ge=0)


class Track(_Request):
    """Start tracking aircraft, which retunes the radio, or stop and go back."""

    cmd: Literal["track"]
    on: bool


class Scan(_Request):
    """Start scanning a band, which retunes the radio, or with ``null`` stop and go back.

    Results are continued if the band is the same as last time. While it is being scanned already,
    only the sensitivity changes.
    """

    cmd: Literal["scan"]
    settings: ScanSettings | None


class ListenToChannel(_Request):
    """Stop scanning and receive this frequency with the mode and bandwidth of the band."""

    cmd: Literal["scan_listen"]
    freq: float = Field(ge=0, le=TUNER_FREQ_RANGE[1])


class ClearScan(_Request):
    """Forget what the scanner has heard."""

    cmd: Literal["scan_clear"]


class SetSstv(_Request):
    """Switch SSTV decoding on or off, or change its frequency or mode."""

    cmd: Literal["sstv"]
    settings: SstvSettings


class DecodeRecording(_Request):
    """Look for SSTV pictures in a recording, in the background."""

    cmd: Literal["sstv_file"]
    recording: str = Field(max_length=255)


class CancelDecoding(_Request):
    """Stop decoding a recording."""

    cmd: Literal["sstv_cancel"]


class Listen(_Request):
    """Start or stop sending audio to this browser."""

    cmd: Literal["audio"]
    on: bool


class Ack(_Message):
    """The browser has received rows up to ``seq``. Not answered."""

    cmd: Literal["ack"]
    seq: int = Field(ge=0, le=0xFFFFFFFF)


EngineCommand = (
    Start
    | Stop
    | Center
    | SetReceiver
    | SetSpectrum
    | SetGain
    | SetPpm
    | SetBiasTee
    | StartRecording
    | StopRecording
    | Playback
    | Track
    | Scan
    | ListenToChannel
    | ClearScan
)


class SetLocation(_Request):
    """Set, or with ``null`` forget, where the antenna is. Stored on this computer only."""

    cmd: Literal["location"]
    location: Location | None


class SetAutoRecord(_Request):
    """Choose whether passes of the space station are recorded by themselves."""

    cmd: Literal["auto_record"]
    on: bool
    min_elevation: float = Field(ge=0, le=90)


class UpdateOrbit(_Request):
    """Download new orbit data."""

    cmd: Literal["update_orbit"]


PassCommand = SetLocation | SetAutoRecord | UpdateOrbit
SstvCommand = SetSstv | DecodeRecording | CancelDecoding
Command = Annotated[
    EngineCommand | SstvCommand | PassCommand | Listen | Ack, Field(discriminator="cmd")
]
_commands: TypeAdapter[Any] = TypeAdapter(Command)


def parse_command(text: str) -> EngineCommand | SstvCommand | PassCommand | Listen | Ack:
    """Validate one incoming JSON message.

    Raises:
        pydantic.ValidationError: For anything that isn't exactly a known command.
    """
    cmd: EngineCommand | SstvCommand | PassCommand | Listen | Ack = _commands.validate_json(text)
    return cmd
