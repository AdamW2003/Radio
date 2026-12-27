"""WebSocket messages.

**Text frames** are JSON. The browser sends :data:`Command` objects, each with an ``id``, and
gets ``{"type": "reply", "id": …, "ok": …}`` back. The server also pushes ``hello`` (once),
``state``, ``sstv``, ``meteor`` and ``passes`` (on every change), ``packets`` (likewise, at most
twice a second), ``satellites`` (on every change,
and every ten minutes), ``stats`` (twice a second), ``meter`` (ten times a second), ``aircraft``,
``ships``, ``balloons``, ``sensors``, ``echoes`` and ``rds`` (at most once a second, when they have
changed) and ``scan`` (at most twice a second, likewise).

While the radio is scanning, ``state`` has ``"scanning": true``. Its ``source`` and ``receiver`` are
then those that the radio goes back to, ``tuner`` shows the dongle as it is, and there are no
waterfall rows.

The ``aircraft`` message is the whole picture of the traffic, not a change to the last one. Unknown
values are ``null``, never 0::

    status        "live": receiving at 1090 MHz; "paused": a satellite pass has the radio;
                  "playback": the signal comes from a recording; "stopped"
    started_here  tracking was started by the ``track`` command, which can also end it
    source        "rtlsdr", "simulated" or "recording": where these aircraft were received
    messages      ADS-B messages received since the stream began
    time          when the picture was right, in seconds since 1970; it stands still unless
                  the status is "live" or "playback"
    reach_km      farthest distance received since the stream began in each of 36 directions, from
                  north clockwise; null without a location or if there is none yet
    aircraft      a list of
      icao                  address, six hex digits ("~" in front: not assigned by a country)
      callsign, latitude, longitude, altitude_ft (barometric), on_ground
      speed_kt, speed_type  "ground", or "true" or "indicated" airspeed
      track_deg, track_type "track" over the ground, or "heading" of the nose
      vertical_rate_fpm, signal_db (dBFS), messages
      category              kind of aircraft: "A1" (light) to "A5" (heavy), "A6" (fast), "A7"
                            (helicopter), "B1" (glider), "B2" (balloon), "B6" (drone), "C1" (car)
      gnss_minus_baro_ft    height above the WGS84 ellipsoid less barometric altitude
      squawk, emergency     "none", "general", "medical", "fuel", "radio", "unlawful" or "downed"
      selected_altitude_ft, selected_by ("pilot" or "computer"), selected_heading_deg,
      pressure_hpa, modes   what the autopilot and altimeter are set to; modes is a list of what is
                            on, such as "autopilot" or "approach"
      adsb_version (0 to 2), accuracy_m   of the equipment and the position, as it claims
      seen_s, position_s    seconds from the last message and position to ``time``
      stale                 nothing heard for 15 s; after 60 s it leaves the list
      distance_km, bearing_deg   from the stored location
      trail                 up to 60 positions, [latitude, longitude, altitude_ft], oldest first

All of this is received. What radiokit infers from it, such as the airline or the closest
approach, is worked out in the browser (``lib/flight.ts``) and isn't in the message.

The ``ships`` message is the same for AIS. Everything in it is what a transmitter claims, and texts
can contain any of the characters `` !"#$%&'()*+,-./0-9:;<=>?@A-Z[\\]^_``::

    status, started_here, source, time   as above, receiving at 162 MHz
    messages      AIS messages received since the stream began
    types         how many of them there were of each type, by number; most aren't read
    ships         a list of, at most 300
      mmsi                  nine digits
      kind                  "ship", "base" (station on shore), "aid" (to navigation), "sar" (search
                            and rescue aircraft) or "beacon" (distress)
      station               "A" or "B", the class of a ship's equipment
      name, callsign, imo, destination, eta (UTC, "month-day hour:minute" or a part of that)
      ship_type             in words, also for aids to navigation
      length_m, beam_m, draught_m
      virtual, off_position only for aids to navigation: exists only as a message; has drifted
      latitude, longitude, speed_kn, course (over ground), heading (of the bow)
      turning               "left", "right" or null: straight on, or unknown
      status                navigational status, in words
      altitude_m            of an aircraft
      signal_db, messages, seen_s, position_s, distance_km, bearing_deg   as above
      stale                 not heard for several times as long as usual: 2 min, or 10 min if it
                            isn't moving. After 10 and 30 min it leaves the list
      trail                 up to 40 positions, [latitude, longitude], oldest first

The ``balloons`` message is the same for weather balloons (Vaisala RS41 radiosondes). Texts can
contain any printable ASCII character. A value that a sonde didn't send is ``null``::

    status, started_here, source, time   as above, receiving any part of 400.15 to 406 MHz
    messages      frames received since the stream began; each sonde sends one per second
    problem       why tracking ended by itself, or null
    search        where the radio listens
      phase         "searching": going through the band; "staying": where something was found;
                    "manual": at a frequency that was typed in; "fixed": the radio was not tuned
                    for balloons, but receives a part of their band; null if it doesn't
      freq          Hz, what was typed in
      window        [from, to] in Hz: what is received or searched now, or null
      part, parts   how far the sweep is, from 1; null unless searching
      sweeps        sweeps in which no sonde was found, since one last was
      patience_s    staying: seconds until it searches again, unless a sonde is read before
    signals       a list of what is as wide as a sonde, but can't be read (freq in Hz, snr_db): too
                  weak, of another type, or no sonde at all
    balloons      a list of, at most 50
      serial, kind          such as "RS41-SGP"; "RS41" until it is known exactly
      encrypted             a military one: only serial, frame, battery_v and the signal are known
      freq, set_freq        measured with the dongle; what the transmitter is set to. Hz
      frame                 seconds since the sonde was switched on
      time, time_scale      ISO 8601; "GPS" (18 s ahead of UTC) or "UTC"
      latitude, longitude, altitude_m (above the WGS84 ellipsoid)
      speed_ms, track       over the ground, and degrees from north
      climb_ms              up is positive
      satellites            used for the position, or received (time_scale "UTC")
      battery_v, temperature_c, humidity (%), pressure_hpa (only with a sensor)
      calibration           parts of 51 received; temperature and humidity need most of them
      noticed_descent       the sonde itself has noticed that it falls
      kill_countdown_s      until the transmitter switches off; null while the timer isn't running
      kill_after_s          what that timer is set to
      xdata                 a list of texts from attached instruments, not interpreted
      signal_db, snr_db (relative to the noise in the same width)
      frames, corrected     received, and bytes in them that were wrong and repaired
      seen_s, position_s, stale, distance_km, bearing_deg   as above. Stale after 30 s; after
                            3 hours it leaves the list
      trail                 up to 240 positions of the whole flight, [latitude, longitude,
                            altitude_m], oldest first. The longer it is, the farther apart
     and these, which radiokit infers:
      flight                "ascending", "burst" (within the last minute), "descending", "level" or
                            "landed" (it fell, and now stays where it is)
      burst                 it was seen rising and now falls
      highest_m             highest altitude received
      elevation_deg         above the horizon, from the stored location
      landing               where it will probably land, or null if it isn't known (yet) or on the
                            ground. Found by simulating the rest of the flight a thousand times
                            with the winds it has measured itself:
        latitude, longitude, distance_km, bearing_deg   middle of the simulated landings
        radius_km             9 of 10 of them are this close to that
        in_s, between_s       seconds until then, negative if that has passed; [earliest, latest]
                              have 8 of 10 between them
        burst_m               the altitude of the burst in the middle of them; null once it has
        wind_known            part of the time until the landing with a measured wind, 0 to 1
        half, most            outlines [[latitude, longitude], …] with 50% and 90% of them inside
        points                50 of them, [latitude, longitude]
      estimated_pressure_hpa   from the altitude in a standard atmosphere, without a sensor

The ``sensors`` message is the same for wireless sensors, decoded by rtl_433. All texts come from
strangers' transmitters: short, printable, and never to be shown as HTML::

    status, started_here, source, messages, time   as above, receiving one of the bands
    band          what is received, or was last: id ("433", "868", "315", "915" or "custom"), freq
                  in Hz, name, where
    installed     whether rtl_433 is there; version   of it, once it has been used, or null
    problem       why nothing is decoded at the moment, or null; gave_up   it has to be started anew
    listened_s    seconds listened since the stream began
    lost_s        seconds of signal that were lost or skipped
    malformed     lines of rtl_433 that weren't understood
    sensors       a list of, at most 200, and those of the user that haven't been heard
      key                   for commands
      model, id, channel    as sent; others can have the same, and it can change with the battery
      type                  "tyre", "weather", "home", "energy" or "other"
      name, mine, warn_battery, min_pressure_bar   what the user has set
      warnings              a list of "battery" and "pressure", only for the user's own
      readings              a list of: name, label, value, unit, seen_s, points (in the history).
                            Pressure is in bar for tyres, otherwise in hPa
      flags                 a list of: label, on, matters (being on is a reason to look)
      others                fields that aren't understood, as they came
      battery               1 is good, 0 is low, some send values between; battery_low
      checked               how rtl_433 knows that it was received as sent, or null: no checksum
      freq                  measured with the dongle, Hz
      signal_db (dBFS), snr_db
      transmissions         repetitions within two seconds count as one
      interval_s            usually between two of them, or null: too few to tell
      seen_s                null: not heard since listening was started
      stale                 not heard for three of its intervals, at most 5 min. After 10 min it
                            leaves the list, unless it is the user's own

The values for the charts of a sensor come from ``GET /api/sensors/{key}/history``: a list of name,
label, unit and points, [seconds since 1970, value].

The ``scan`` message is likewise everything the scanner knows::

    status        "scanning"; "paused": a satellite pass has the radio; "stopped"
    problem       why scanning ended by itself, if the radio itself goes on, or null
    threshold_db  how far above the noise a signal has to be
    time          of the latest look, in seconds since 1970, or null
    band          what these results are of, or null if there are none: id, name, start, stop,
                  first (channel), spacing, mode, bandwidth_hz (to listen with)
    source        "rtlsdr" or "simulated": where they were received
    continuous    the band is watched all the time, without hopping
    looks         complete sweeps so far
    look_s        length of one look at a frequency, in seconds
    revisit_s     measured time from one look at a frequency to the next, or null
    spectrum      low and high (Hz), and two lists of whole dBFS that divide this range evenly:
                  level (latest) and max (strongest so far); null where nothing was received yet
    channels      those heard at least once, by frequency; at most 200
      freq              to tune to, Hz
      heard, looks      heard in this many of so many looks
      level_db, max_db  strongest point of its spectrum in the latest look, and ever (dBFS)
      first_heard, last_heard   seconds since 1970
      active            heard in the latest look, and the radio is scanning
      always_on         heard in at least 95% of 20 looks or more
    dropped       there were more than 200; those heard least were left out

The ``echoes`` message is about listening for meteors (not for Meteor-M satellites, which is
``meteor``)::

    status        "live"; "paused": a satellite pass has the radio; "stopped"
    problem       why listening ended by itself, or null
    history_problem  why echoes aren't being saved, or null
    transmitter   the one listened to, or the last one, or null: id, name, freq, kind ("carrier" or
                  "fm")
    source        "rtlsdr" or "simulated": where the echoes were received
    ready         the noise is known, and echoes are found
    noise_db      noise per Hz relative to full scale, or null
    overloaded    the receiver was overloaded in the last 10 s
    following     how many echoes are going on
    usual_shift_hz   where most trails are, or null while there were too few: how wrong the
                  receiver's frequency is
    last_hour     probable: number of probable meteors, others, and listened_s of 3600
    clips         on, limit_mb, count and used_mb (of what was saved), folder, and problem: why none
                  are being saved, or null
    echoes        the latest 150, the oldest first
      id, time              seconds since 1970, by this computer's clock
      length_s, peak_db (over the noise in 25 Hz), shift_hz, drift_hz_s, width_hz, decay_db_s,
      sweep_hz, sweep_s     received; null if it couldn't be measured
      type, reason          inferred: "short" or "long" trail, "head" echo, "moving" (aircraft or
                            satellite), "interference" or "unclear", and why
      probable              counts as a probable meteor
      detailed              ``GET /api/echoes/{id}`` has more; not for those from before a restart
      clip                  ``GET /api/echoes/{id}/clip.wav`` has its sound

One receiver can't tell where a meteor was, nor which shower it belongs to. Browsers must not imply
that. What was measured of one echo, with a small spectrum, comes from ``GET /api/echoes/{id}``, and
the transmitters, ranked for the stored location by calculation, from
``GET /api/echoes/transmitters``. ``GET /api/echoes/history?source=&freq=&days=`` has what was heard
in quarters of an hour, those in which nobody listened left out, and
``GET /api/echoes/export/echoes.csv`` and ``hours.csv`` have the same for other programs.
``GET /api/echoes/showers`` has the calendar of meteor showers, from published lists, and for the
stored location where their radiants are in the sky and the best hours. It is calculated, not
received.

``meter`` has ``snr_db`` during a satellite pass: how far the signal is above the noise.

Tracks and passes in the ``satellites`` message are **calculated from orbit data**, not received.
They don't need the radio, but a location, which itself is only in ``passes``, a message about the
space station alone::

    satellites    all that radiokit knows, in the user's order: if two pass at the same time, the
                  first is received. A list of
      id, name, catalog_number, notes
      downlinks             a list of id, name, type ("sstv", "packet", "lrpt"), freq, bandwidth_hz
      shown, downlink       chosen by the user: whether it is shown, and the id of its downlink
      auto_record, min_elevation   likewise: whether passes at least this high are recorded
      epoch                 time for which the orbit data is right, or null if there is none
      problem               why its last download failed, or null
      track                 null if it isn't shown or nothing is known, else
        start, step_s       time of the first point in seconds since 1970, and between points
        period_s            length of one orbit
        points              for one orbit and at least 10 minutes from now, each a list of
                            latitude, longitude, altitude_km, coverage_km (how far around the point
                            below it the satellite is above the horizon), and its place as seen by
                            the user: km to the east, to the north and up
    passes        of the satellites that are shown, and others that will have the radio, by the time
                  they rise; at most 40
      id                    stays the same when the pass is calculated again
      satellite             its id
      rise, culmination, set, max_elevation
      rise_azimuth, culmination_azimuth, set_azimuth
      path                  25 pairs of azimuth and elevation, evenly spaced from rise to set
      plan                  null if nobody wants to receive it, else what will become of it: status
        "receiving", "stopped" (its recording was, but the radio is still there)
        "planned"           requested: the user asked for this pass
        "skipped"           reason: "overlap" (by: id of the pass that is received instead,
                            requested), "low", "declined", "failed" or "stopped"
    orbit         next_update: earliest time for a download, or null; updating: one is under way
    receiving     the pass that has the radio, or null: pass, satellite and downlink (ids), until,
                  recording (false if the user has stopped it)
    notice        satellite and message: why its pass is not being recorded, or null
    bytes_per_s, margin_s   to tell the size of a recording, which begins and ends this much earlier
                  and later than the pass

Between two points, browsers calculate position, direction, distance and Doppler shift themselves
(``frontend/src/lib/satellites.ts``).

The ``meteor`` message is about making weather images from recordings, on every change::

    satdump       whether the program that does it is installed
    gallery_rev   changes when the images from ``GET /api/meteor`` have changed
    job           the latest one, or null: recording (its id), running, cancelled
      rate                  72 or 80 (thousand symbols per second); one is tried after the other
      step, progress        "demodulating", "decoding", "images" or null, and 0 to 1 within it
      found                 id of the pass in the gallery, or null: there was no image in it
      problem               why it failed, or null. Finding nothing is not a failure
      snr_db                best signal while it was recorded, dB above the noise, or null

The ``packets`` message is what was read of packet radio, during a pass or from a recording. A new
one of these replaces what was there. All of it is what somebody sent, under any name; texts can
contain any printable character::

    receiving     frequency on which packets are being read, or null
    from          null if nothing was read yet, else: recording (its id, or null), simulated, freq
                  (null for a recording of audio), started
    count         packets so far
    packets       the latest 60, the newest first: id (counts up), time, source, destination, path
                  (``*`` after the last station that relayed it)
      report                "position", "object", "message", "status" or "other"
      name, to              of an object that is reported on; whom a message is for
      text                  comment, message or status, or all of it if it isn't understood
      signal_db (dBFS), offset_hz   null for audio; the offset is measured, and includes both the
                            Doppler shift and the dongle's error
    stations      those heard, and objects they report on, at most 200, the latest first
      id, name, reporter    id: letters, digits and a hyphen; reporter: null for a station itself
      packets, time, relayed_by (a list)
      latitude, longitude   as they claim, or null
      within_km             it can be this far from there, or null: as exact as they come
      symbol, course, speed_kn, altitude_m, text
      distance_km, bearing_deg   from the stored location
    job           the latest recording, or null: recording, running, progress, found, problem, freq

The ``rds`` message is what the FM station that is listened to says about itself. All of it is what
somebody sent, but texts only contain characters of the RDS set, so no control characters. After a
change of frequency an empty one is sent at once::

    status        "receiving"; "searching": for less than 5 seconds; "none": nothing so far, as is
                  normal for a weak station and one without RDS; "edge": less than 100 kHz of the
                  band on one side of the station; "off": not listening in WBFM
    freq          the station that all of this is about, or null
    quality       blocks received without errors in the last 5 seconds, in percent and steps of 5,
                  or null
    pi            code of the programme, four hex digits
    name          up to 8 characters, confirmed; null until then
    name_changes  the station sends changing texts in place of its name
    text          radio text, up to 64 characters
    programme_type, programme_type_name, names_from
                  0 to 31, what that means, or null, and in which list: "RDS" (Europe) or "RBDS"
                  (North America), which is used with 75 µs of de-emphasis
    traffic_programme, traffic_announcement, music   true, false or null; music false is speech
    clock         local time as the station sends it, ISO 8601 with its time zone. Often wrong

Where a weather image is on the ground comes from ``GET /api/meteor/{pass}/{file}/map``, a grid of
calculated places (:meth:`radiokit.server.swath.Swath.mesh`), and how far its coastlines are from
those of the map from ``GET /api/meteor/{pass}/{file}/coast``
(:class:`radiokit.server.swath.Comparison`, or null if that can't be told).

``hello`` has the bands and limits on offer in ``scan``, see
:func:`radiokit.server.scanplan.scan_options`, and the bands for sensors in ``sensors``,
with ``psi_per_bar`` for showing the pressure of tyres in both units.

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

Row of the spectrum of echoes (type 4), about four times a second: a 32-byte header followed by
``width`` bytes::

    0       u8    frame type = 4
    1       u8    protocol version = 1
    2       u16   width
    4       u32   sequence number (mod 2**32)
    8       f64   when it ended, seconds since 1970
    16      f32   distance of the first and last byte from the transmitter's frequency, Hz
    20      f32   dB value of byte 0; 0 dB is the noise at that frequency
    24      f32   dB per step
    28      4 B   reserved, zero
    32      u8[]  greatest strength per frequency since the row before, ascending frequency

The last ten minutes of them, one after the other, come from ``GET /api/echoes/spectrum``.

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
from radiokit.meteors.transmitters import TransmitterKind
from radiokit.rs41 import BAND
from radiokit.sensors.bands import BANDS as SENSOR_BANDS
from radiokit.sensors.bands import OFFSET_HZ, Band
from radiokit.sensors.bands import custom_band as sensor_band
from radiokit.server.config import Location, SourceConfig, SpectrumSettings, SstvSettings
from radiokit.server.echoclips import ClipSettings
from radiokit.server.receiver import AUDIO_RATE, ReceiverSettings
from radiokit.server.scanplan import (
    BANDS,
    DEFAULT_THRESHOLD_DB,
    MAX_THRESHOLD_DB,
    MIN_THRESHOLD_DB,
    ScanBand,
    ScanMode,
    custom_band,
)
from radiokit.server.sensors import MAX_NAME
from radiokit.server.tracking import Tracked

__all__ = [
    "AUDIO_HEADER",
    "PROTOCOL_VERSION",
    "ROW_HEADER",
    "SSTV_HEADER",
    "WIRE_DB_MAX",
    "WIRE_DB_MIN",
    "Ack",
    "CancelDecoding",
    "CancelMeteor",
    "Center",
    "ClearScan",
    "Command",
    "DecodeMeteor",
    "DecodeRecording",
    "EngineCommand",
    "Listen",
    "ListenForMeteors",
    "ListenTo",
    "MeteorCommand",
    "PassCommand",
    "Playback",
    "RecordPass",
    "Scan",
    "ScanCommand",
    "ScanRange",
    "SetAutoRecord",
    "SetBiasTee",
    "SetClips",
    "SetGain",
    "SetLocation",
    "SetPpm",
    "SetReceiver",
    "SetSatellite",
    "SetSatelliteOrder",
    "SetSensor",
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
    """Start tracking aircraft, ships or balloons, or listening for sensors, or stop and go back.

    Starting retunes the radio. For balloons, ``freq`` is where to listen, instead of searching the
    band. For sensors, ``band`` is one of the ids in ``hello``, or ``freq`` a frequency of one's own
    choice. The command can be repeated to listen elsewhere.
    """

    cmd: Literal["track"]
    on: bool
    what: Tracked = "aircraft"
    freq: float | None = None
    band: str | None = Field(default=None, max_length=10)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.what == "sensors":
            if self.on:
                _ = self.sensor_band
            return self
        if self.band is not None:
            raise ValueError("only sensors have bands to choose from")
        if self.freq is not None:
            if self.what != "balloons":
                raise ValueError("only balloons can be tracked on a frequency of your choice")
            if not BAND[0] <= self.freq <= BAND[1]:
                raise ValueError("Weather balloons transmit between 400.15 and 406 MHz.")
        return self

    @property
    def sensor_band(self) -> Band:
        """Where to listen for sensors."""
        if (self.freq is None) == (self.band is None):
            raise ValueError("choose a band or a frequency")
        if self.freq is not None:
            lowest, highest = TUNER_FREQ_RANGE
            if not lowest <= self.freq <= highest - OFFSET_HZ:
                raise ValueError("That is outside of what the dongle can receive.")
            return sensor_band(self.freq)
        if self.band not in SENSOR_BANDS:
            raise ValueError("there is no such band")
        return SENSOR_BANDS[self.band]


class SetSensor(_Request):
    """Name a sensor, or mark it as the user's own. With neither, it is forgotten.

    ``key`` is from the ``sensors`` message. What isn't given stays as it is.
    """

    cmd: Literal["sensor"]
    key: str = Field(pattern=r"^[0-9a-f]{12}$")
    name: str = Field(default="", max_length=MAX_NAME)
    mine: bool = False
    warn_battery: bool = True
    min_pressure_bar: float | None = Field(default=None, ge=0.5, le=15)

    @property
    def changes(self) -> dict[str, Any]:
        """The settings that were given."""
        return self.model_dump(exclude_unset=True, exclude={"id", "cmd", "key"})


class ScanRange(_Message):
    """A range of the user's choice to scan. ``spacing`` null is the usual one of the mode."""

    start: float
    stop: float
    mode: ScanMode
    spacing: float | None = None


class Scan(_Request):
    """Start scanning, which retunes the radio, or stop and go back.

    ``band`` is one of the ids in ``hello``, or a range. Naming the band that is being scanned
    changes the sensitivity.
    """

    cmd: Literal["scan"]
    on: bool
    band: str | ScanRange | None = None
    threshold_db: float = Field(
        default=DEFAULT_THRESHOLD_DB, ge=MIN_THRESHOLD_DB, le=MAX_THRESHOLD_DB
    )

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.on:
            _ = self.scan_band
        return self

    @property
    def scan_band(self) -> ScanBand:
        """What to scan."""
        b = self.band
        if isinstance(b, ScanRange):
            return custom_band(b.start, b.stop, b.mode, b.spacing)
        if b is None or b not in BANDS:
            raise ValueError("there is no such band")
        return BANDS[b]


class ListenForMeteors(_Request):
    """Start listening for meteors, which retunes the radio, or stop and go back.

    To echoes of one of the transmitters of ``GET /api/echoes/transmitters``, or of whatever
    transmits on ``freq``.
    """

    cmd: Literal["echoes"]
    on: bool
    transmitter: str | None = Field(default=None, max_length=40)
    freq: float | None = Field(default=None, ge=TUNER_FREQ_RANGE[0], le=TUNER_FREQ_RANGE[1])
    kind: TransmitterKind = "carrier"

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.on and (self.transmitter is None) == (self.freq is None):
            raise ValueError("choose a transmitter or a frequency")
        return self


class SetClips(_Request):
    """Choose whether clips of probable meteors are saved. Stops at the limit, deletes nothing."""

    cmd: Literal["clips"]
    settings: ClipSettings


class ClearScan(_Request):
    """Forget what the scanner has found."""

    cmd: Literal["scan_clear"]


class ListenTo(_Request):
    """Receive this, whatever the radio is doing, starting it if it is stopped."""

    cmd: Literal["listen"]
    settings: ReceiverSettings


class SetSstv(_Request):
    """Switch SSTV decoding on or off, or change its frequency or mode."""

    cmd: Literal["sstv"]
    settings: SstvSettings


class DecodeMeteor(_Request):
    """Make weather images from a recording with SatDump, in the background."""

    cmd: Literal["meteor"]
    recording: str = Field(max_length=255)


class CancelMeteor(_Request):
    """Stop making weather images."""

    cmd: Literal["meteor_cancel"]


class DecodeRecording(_Request):
    """Look for SSTV pictures in a recording, in the background."""

    cmd: Literal["sstv_file"]
    recording: str = Field(max_length=255)


class CancelDecoding(_Request):
    """Stop decoding a recording."""

    cmd: Literal["sstv_cancel"]


class DecodePackets(_Request):
    """Read the packets in a recording, in the background."""

    cmd: Literal["packets"]
    recording: str = Field(max_length=255)


class CancelPackets(_Request):
    """Stop reading packets from a recording."""

    cmd: Literal["packets_cancel"]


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
    | ListenForMeteors
    | ListenTo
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


class SetSatellite(_Request):
    """Choose whether a satellite is shown, which of its downlinks is used, and which passes are
    recorded by themselves (``null``: as before)."""

    cmd: Literal["satellite"]
    satellite: str = Field(max_length=40)
    shown: bool
    downlink: str = Field(max_length=40)
    auto_record: bool | None = None
    min_elevation: float | None = Field(default=None, ge=0, le=90)


class SetSatelliteOrder(_Request):
    """Choose which satellite is received if two pass at the same time. Contains all of them."""

    cmd: Literal["satellite_order"]
    satellites: list[Annotated[str, Field(max_length=40)]] = Field(max_length=100)


class RecordPass(_Request):
    """Receive one pass, now or when it begins, or don't, which also ends its recording."""

    cmd: Literal["record_pass"]
    pass_id: str = Field(max_length=80)
    on: bool


class UpdateOrbit(_Request):
    """Download new orbit data."""

    cmd: Literal["update_orbit"]


PassCommand = (
    SetLocation | SetAutoRecord | SetSatellite | SetSatelliteOrder | RecordPass | UpdateOrbit
)
ScanCommand = ClearScan
SstvCommand = SetSstv | DecodeRecording | CancelDecoding
MeteorCommand = DecodeMeteor | CancelMeteor
PacketCommand = DecodePackets | CancelPackets
AnyCommand = (
    EngineCommand
    | ScanCommand
    | SstvCommand
    | MeteorCommand
    | PacketCommand
    | PassCommand
    | SetClips
    | SetSensor
    | Listen
    | Ack
)
Command = Annotated[AnyCommand, Field(discriminator="cmd")]
_commands: TypeAdapter[Any] = TypeAdapter(Command)


def parse_command(text: str) -> AnyCommand:
    """Validate one incoming JSON message.

    Raises:
        pydantic.ValidationError: For anything that isn't exactly a known command.
    """
    cmd: AnyCommand = _commands.validate_json(text)
    return cmd
