"""The sound of echoes, and saving it within a limit."""

from __future__ import annotations

import io
import wave
from pathlib import Path

import numpy as np
import pytest

from radiokit.dsp.types import ComplexArray, FloatArray
from radiokit.meteors.channel import NARROW_RATE
from radiokit.meteors.clips import CLIP_RATE, LONGEST_S, ClipFolder, ClipsFullError, Tape, as_wav

T0 = 1_800_000_000.0
FREQ = 143.05e6
LIMIT = 10_000_000


def tone(freq: float, seconds: float, rate: float = NARROW_RATE) -> ComplexArray:
    t = np.arange(round(seconds * rate)) / rate
    return np.exp(2j * np.pi * freq * t).astype(np.complex64)


def pitch(sound: FloatArray) -> float:
    spectrum = np.abs(np.fft.rfft(sound * np.hanning(sound.size)))
    return float(np.argmax(spectrum) * CLIP_RATE / sound.size)


@pytest.mark.parametrize("shift", [-600.0, 0.0, 120.0, 1500.0])
def test_a_carrier_is_heard_as_a_tone(shift: float) -> None:
    tape = Tape("carrier")
    for k in range(20):
        tape.add(0.001 * tone(shift, 0.5), k * 0.5)
    clip = tape.cut(4.0, 6.0)
    assert clip.size == 4 * CLIP_RATE
    assert pitch(clip) == pytest.approx(1000 + shift, abs=2)
    assert np.max(np.abs(clip)) == pytest.approx(0.8, abs=0.01)


def test_what_is_far_below_the_carrier_is_not_folded_into_the_sound() -> None:
    tape = Tape("carrier")
    # The first is 40 dB stronger, and without a filter it would be heard at 1100 Hz.
    tape.add(tone(-2100, 4) + 0.01 * tone(0, 4), 0.0)
    assert pitch(tape.cut(1.5, 2.5)) == pytest.approx(1000, abs=2)


def test_a_station_is_heard_as_its_program() -> None:
    rate = 128e3
    t = np.arange(int(4 * rate)) / rate
    station = np.exp(1j * 50e3 / 700 * np.sin(2 * np.pi * 700 * t)).astype(np.complex64)
    tape = Tape("fm")
    for k in range(8):
        tape.add(station[k * 64_000 : (k + 1) * 64_000], k * 0.5)
    assert pitch(tape.cut(1.5, 2.5)) == pytest.approx(700, abs=2)


def test_a_clip_is_as_long_as_its_echo_but_not_longer_than_allowed() -> None:
    tape = Tape("carrier")
    for k in range(400):
        tape.add(tone(0, 0.5), k * 0.5)
    assert tape.cut(150.0, 150.2).size == round(2.2 * CLIP_RATE)
    assert tape.cut(100.0, 190.0).size == LONGEST_S * CLIP_RATE
    assert tape.cut(199.0, 199.9).size == 2 * CLIP_RATE  # the end hasn't been received
    assert tape.cut(1.0, 2.0).size == 0  # too long ago
    assert len(tape._pieces) < 330


def test_lost_samples_are_silent() -> None:
    tape = Tape("carrier")
    tape.add(tone(0, 2.0), 0.0)
    tape.add(tone(0, 2.0), 3.0)
    clip = tape.cut(1.0, 4.0)
    assert clip.size == 5 * CLIP_RATE
    assert not np.any(clip[round(2.01 * CLIP_RATE) : round(2.99 * CLIP_RATE)])
    assert np.any(clip[round(3.1 * CLIP_RATE) :])


def test_wav_files_are_valid() -> None:
    with wave.open(io.BytesIO(as_wav(np.array([0.0, 0.5, -2.0], dtype=np.float32)))) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, CLIP_RATE)
        assert np.frombuffer(w.readframes(9), "<i2").tolist() == [0, 16383, -32767]


# -- the folder ------------------------------------------------------------------------------------
def test_files_are_named_by_time_and_frequency_only(tmp_path: Path) -> None:
    clips = ClipFolder(tmp_path / "new")
    assert not clips.folder.exists()
    clips.save(T0 + 0.126, FREQ, b"sound", LIMIT)
    (path,) = clips.folder.iterdir()
    assert path.name == "2027-01-15T08-00-00.13Z_143.050MHz.wav"
    assert clips.path(T0 + 0.126, FREQ) == path
    assert clips.path(T0, FREQ) is None
    assert ClipFolder(clips.folder).count == 1  # found again after a restart


def test_nothing_is_deleted_or_overwritten_at_the_limit(tmp_path: Path) -> None:
    clips = ClipFolder(tmp_path)
    wav = b"x" * 1_000_000
    with pytest.raises(ClipsFullError, match="limit of 10 MB"):
        for k in range(20):
            clips.save(T0 + k, FREQ, wav, LIMIT)
    saved = sorted(tmp_path.iterdir())
    assert len(saved) == clips.count == 10
    assert clips.used_bytes <= LIMIT
    clips.save(T0, FREQ, b"other", 2 * LIMIT)  # the same moment: the file stays as it is
    assert saved[0].read_bytes() == wav
    # Once the user has made room, it goes on.
    for path in saved[:3]:
        path.unlink()
    clips.save(T0 + 50, FREQ, wav, LIMIT)
    assert clips.count == 8


def test_the_disk_is_not_filled(tmp_path: Path) -> None:
    with pytest.raises(ClipsFullError, match="disk"):
        ClipFolder(tmp_path, min_free_bytes=10**18).save(T0, FREQ, b"x", LIMIT)
    assert not list(tmp_path.iterdir())
