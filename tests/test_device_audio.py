"""Finding dongles, the checks of ``radio doctor``, and sound output, with neither a dongle, nor its
library, nor a sound card."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from typer.testing import CliRunner

from fake_rtlsdr import R820T_GAINS, FakeRtlSdr
from radiokit import device
from radiokit.cli.main import app
from radiokit.device import LibrtlsdrUnavailableError, diagnose, list_devices, open_rtlsdr
from radiokit.sinks import AudioSink, AudioUnavailableError


# -- dongles -------------------------------------------------------------------------------------
class Library:
    """Stands in for librtlsdr as pyrtlsdr loads it."""

    _name = "librtlsdr-test.so"

    def __init__(self, dongles: list[FakeRtlSdr | Exception]) -> None:
        self.dongles = dongles
        self.rtlsdr_set_bias_tee = None

    def rtlsdr_get_device_count(self) -> int:
        return len(self.dongles)

    def rtlsdr_get_device_name(self, index: int) -> bytes:
        return b"Generic RTL2832U"

    def rtlsdr_get_device_usb_strings(self, index: int, *buffers: Any) -> int:
        for buffer, text in zip(
            buffers, (b"RTLSDRBlog", b"[V3]", b"0000000%d" % index), strict=True
        ):
            buffer[: len(text)] = list(text)
        return 0


def attach(monkeypatch: pytest.MonkeyPatch, *dongles: FakeRtlSdr | Exception) -> Library:
    library = Library(list(dongles))

    def open_one(device_index: int, serial_number: str | None) -> Any:
        dongle = library.dongles[device_index]
        if isinstance(dongle, Exception):
            raise dongle
        return dongle

    module = SimpleNamespace(librtlsdr=library, RtlSdr=open_one)
    monkeypatch.setitem(sys.modules, "rtlsdr", module)
    return library


@pytest.fixture
def dongle() -> FakeRtlSdr:
    return FakeRtlSdr()


BUSY = OSError(-6, "LIBUSB_ERROR_BUSY")


def run(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(app, list(args), env={"COLUMNS": "200"})
    assert result.exception is None or isinstance(result.exception, SystemExit)
    return result.exit_code, result.output


def test_dongles_are_listed_and_closed_again(
    monkeypatch: pytest.MonkeyPatch, dongle: FakeRtlSdr
) -> None:
    attach(monkeypatch, dongle, BUSY)
    good, busy = list_devices()
    assert (good.index, good.name) == (0, "Generic RTL2832U")
    assert (good.manufacturer, good.product, good.serial) == ("RTLSDRBlog", "[V3]", "00000000")
    assert good.tuner == device.TUNER_NAMES[5]
    assert good.gains_db == R820T_GAINS
    assert good.error is None
    assert dongle.closed
    # One that another program uses doesn't hide the others.
    assert busy.tuner is None and "kernel driver has claimed it" in str(busy.error)


def test_devices_can_be_listed_without_opening_them(
    monkeypatch: pytest.MonkeyPatch, dongle: FakeRtlSdr
) -> None:
    attach(monkeypatch, dongle)
    code, text = run("devices", "--no-probe")
    assert code == 0
    assert "RTLSDRBlog / [V3]" in text
    assert not dongle.closed and not dongle.calls  # never touched


def test_devices_command(monkeypatch: pytest.MonkeyPatch, dongle: FakeRtlSdr) -> None:
    attach(monkeypatch, dongle, BUSY)
    code, text = run("devices")
    assert code == 0
    assert "49.6" in text and "00000001" in text
    attach(monkeypatch)
    code, text = run("devices")
    assert code == 1 and "no RTL-SDR devices found" in text


def test_why_a_dongle_cannot_be_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    attach(monkeypatch)
    with pytest.raises(RuntimeError, match="no RTL-SDR found"):
        open_rtlsdr()
    attach(monkeypatch, OSError(-3, "LIBUSB_ERROR_ACCESS"))
    with pytest.raises(RuntimeError, match="install the udev rules") as info:
        open_rtlsdr()
    assert isinstance(info.value.__cause__, OSError)  # its number is looked at elsewhere


# -- radio doctor --------------------------------------------------------------------------------
def checks() -> dict[str, tuple[bool | None, str]]:
    return {c.name: (c.ok, c.detail) for c in diagnose()}


def test_doctor_with_a_working_dongle(
    monkeypatch: pytest.MonkeyPatch, dongle: FakeRtlSdr, sound: Sound
) -> None:
    attach(monkeypatch, dongle)
    found = checks()
    assert found["librtlsdr"] == (True, "loaded (librtlsdr-test.so)")
    assert found["bias-tee support"][0] is True
    assert found["devices"] == (True, "1 RTL-SDR device(s) found")
    assert found["open device #0"][0] is True
    assert found["audio (PortAudio)"][0] is True


def test_doctor_with_problems(monkeypatch: pytest.MonkeyPatch) -> None:
    library = attach(monkeypatch, BUSY)
    del library.rtlsdr_set_bias_tee
    monkeypatch.setitem(sys.modules, "sounddevice", None)  # can't be imported
    found = checks()
    assert found["bias-tee support"][0] is False
    assert found["open device #0"][0] is False
    assert found["audio (PortAudio)"][0] is None  # not needed for everything
    code, text = run("doctor")
    assert code == 1
    assert "blacklist-dvb-driver.sh" in text and "docs/linux-setup.md" in text


def test_doctor_without_the_library(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "rtlsdr", None)
    with pytest.raises(LibrtlsdrUnavailableError):
        list_devices()
    ok, detail = checks()["librtlsdr"]
    assert ok is False and "build-librtlsdr-blog.sh" in detail
    assert run("doctor")[0] == 1


# -- sound ---------------------------------------------------------------------------------------
class Sound:
    """Stands in for ``sounddevice``, and for its only stream."""

    def __init__(self) -> None:
        self.settings: dict[str, Any] = {}
        self.calls: list[str] = []
        self.played: list[np.ndarray] = []
        self.too_late = False
        self.broken = False

    def open(self, **settings: Any) -> Sound:
        self.settings = settings
        return self

    def start(self) -> None:
        self.calls.append("start")

    def write(self, samples: np.ndarray) -> bool:
        assert samples.dtype == np.float32 and samples.flags.c_contiguous
        self.played.append(samples)
        return self.too_late

    def stop(self) -> None:
        self.calls.append("stop")
        if self.broken:
            raise OSError("the sound card is gone")

    def close(self) -> None:
        self.calls.append("close")


@pytest.fixture
def sound(monkeypatch: pytest.MonkeyPatch) -> Sound:
    fake = Sound()
    module = SimpleNamespace(OutputStream=fake.open, default=SimpleNamespace(device=(0, 1)))
    monkeypatch.setitem(sys.modules, "sounddevice", module)
    return fake


def test_sound_is_as_loud_as_wanted_and_never_beyond_full_scale(sound: Sound) -> None:
    with AudioSink(48_000, volume=2.0) as sink:
        sink.write(np.array([0.1, -0.2, 0.9, -0.9], np.float32))
    assert sound.settings["samplerate"] == 48_000 and sound.settings["channels"] == 1
    (played,) = sound.played
    assert played.shape == (4, 1)
    assert played[:, 0] == pytest.approx([0.2, -0.4, 1.0, -1.0])
    assert sound.calls == ["start", "stop", "close"]


def test_mono_is_played_on_both_sides(sound: Sound) -> None:
    sink = AudioSink(channels=2)
    sink.write(np.array([0.1, 0.2], np.float32))  # opens it
    sound.too_late = True
    sink.write(np.array([0.3], np.float32))
    sink.close()
    first, second = sound.played
    assert first == pytest.approx(np.array([[0.1, 0.1], [0.2, 0.2]]))
    assert second == pytest.approx(np.array([[0.3, 0.3]]))
    assert sink.underflows == 1


def test_the_sound_card_is_given_back_even_after_an_error(sound: Sound) -> None:
    sink = AudioSink()
    sink.open()
    sound.broken = True
    with pytest.raises(OSError, match="gone"):
        sink.close()
    assert sound.calls[-1] == "close"
    sink.close()  # (closing twice is fine)
    assert sound.calls.count("close") == 1


def test_listening_without_portaudio_says_what_to_do(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    with pytest.raises(AudioUnavailableError):
        AudioSink().open()
    code, text = run("listen", "-f", "100.1M", "--simulate", "-t", "100ms")
    assert code == 1 and "libportaudio2" in text


def test_listen_plays_to_the_sound_card(sound: Sound) -> None:
    code, text = run("listen", "-f", "100.1M", "-r", "1.024M", "--simulate", "-t", "300ms")
    assert code == 0 and "speakers" in text
    assert sum(p.shape[0] for p in sound.played) == pytest.approx(0.3 * 48_000, rel=0.05)
    assert max(float(np.abs(p).max()) for p in sound.played) > 0.01
    assert sound.calls == ["start", "stop", "close"]
