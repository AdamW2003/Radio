"""SSTV: modes, encoder, receiver, decoder plugin and picture files."""

from __future__ import annotations

import datetime as dt
import math
import wave
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from typer.testing import CliRunner

from radiokit.cli.main import app as cli
from radiokit.config.presets import load_presets
from radiokit.decoders import create_decoder
from radiokit.decoders.sstv import SstvDecoder
from radiokit.sources.synthetic import SstvStation, SyntheticSource
from radiokit.sources.wav import WavReader
from radiokit.sstv import MODES, SstvImage, SstvReceiver, color_card, encode_audio
from radiokit.sstv.modes import find_mode, rgb_to_ycc, vis_bits, ycc_to_rgb
from radiokit.sstv.picture import read_png_info, save_png

SAMPLES = Path(__file__).parents[1] / "data" / "samples"
PD120, PD180, ROBOT36 = MODES["pd120"], MODES["pd180"], MODES["robot36"]
FS = 24_000


@cache
def signal(mode: str, seconds: float | None = None, **options: Any) -> np.ndarray:
    """A test card as audio, with half a second of silence around it. ``seconds`` cuts it off."""
    audio = encode_audio(color_card(MODES[mode]), MODES[mode], FS, **options)
    if seconds is not None:
        audio = audio[: round(seconds * FS)]
    pad = np.zeros(FS // 2, np.float32)
    return np.concatenate([pad, audio, pad])


def receive(
    audio: np.ndarray, rate: float = FS, mode: str | None = None, block: int = 5000
) -> list[SstvImage]:
    images: list[SstvImage] = []
    r = SstvReceiver(rate, MODES[mode] if mode else None, on_finish=images.append)
    for i in range(0, audio.size, block):
        r.process(audio[i : i + block].astype(np.float32))
    r.flush()
    return images


def error(image: SstvImage, first: int = 0) -> float:
    """RMS difference (levels) from the test card, over the lines received."""
    a = image.rgb[: image.lines].astype(float)
    b = color_card(image.mode)[first : first + image.lines].astype(float)
    return float(np.sqrt(np.mean((a - b) ** 2)))


# -- the published specification ---------------------------------------------------------------
def test_modes_match_the_dayton_paper() -> None:
    """Totals and codes as printed there; line timings are checked through the totals."""
    assert [(m.vis, m.width, m.height) for m in (PD120, PD180, ROBOT36)] == [
        (95, 640, 496),
        (96, 640, 496),
        (8, 320, 240),
    ]
    assert PD120.duration_s == pytest.approx(126.1, abs=0.05)
    assert PD180.duration_s == pytest.approx(187.1, abs=0.06)
    assert ROBOT36.duration_s == pytest.approx(36.0)
    for m in MODES.values():
        end = m.scans[-1].start_s + m.scans[-1].duration_s
        assert end == pytest.approx(m.period_s)


def test_vis_bits() -> None:
    assert vis_bits(8) == [0, 0, 0, 1, 0, 0, 0, 1]
    assert vis_bits(95) == [1, 1, 1, 1, 1, 0, 1, 0]


def test_color_conversion() -> None:
    """Appendix B: video black and white are 16 and 235; the way back is the inverse."""
    assert rgb_to_ycc(np.array([0, 0, 0])) == pytest.approx([16, 128, 128])
    assert rgb_to_ycc(np.array([255, 255, 255])) == pytest.approx([235, 128, 128], abs=0.6)
    red = rgb_to_ycc(np.array([255, 0, 0]))
    assert red == pytest.approx([81.5, 240, 90.2], abs=0.3)
    rgb = np.random.default_rng(0).integers(0, 256, (500, 3))
    assert np.abs(ycc_to_rgb(rgb_to_ycc(rgb)).astype(int) - rgb).max() <= 1


def test_mode_names() -> None:
    assert find_mode("PD-120") is PD120
    assert find_mode("Robot 36") is ROBOT36
    with pytest.raises(ValueError, match="pd120, pd180, robot36"):
        find_mode("scottie1")


# -- pictures made by others ---------------------------------------------------------------------
def test_recording_made_with_mmsstv() -> None:
    """A CC0 recording from Wikimedia Commons (see data/samples/README.md)."""
    with WavReader(SAMPLES / "sstv_robot36_wikipedia.wav") as wav:
        (image,) = receive(np.concatenate(list(wav.blocks())), wav.sample_rate)
    assert image.mode is ROBOT36
    assert image.complete and image.from_vis
    centers = (18, 62, 110, 158, 206, 255, 302)
    bars = [image.rgb[4:18, x - 8 : x + 8].mean(axis=(0, 1)) for x in centers]
    expected = [(200, 200, 200), (255, 255, 0), (0, 255, 255), (0, 255, 0),
                (255, 0, 255), (255, 0, 0), (0, 0, 255)]  # fmt: skip
    for seen, wanted in zip(bars, expected, strict=True):
        assert seen == pytest.approx(wanted, abs=12)
    assert image.rgb[80:85, 120:300].mean() > 235  # paper-white background


@pytest.mark.parametrize("name", ["PD120", "PD180", "Robot36"])
def test_pictures_from_an_independent_encoder(name: str) -> None:
    """pySSTV (MIT license) was written by others from other sources."""
    color = pytest.importorskip("pysstv.color")
    from PIL import Image

    mode = find_mode(name)
    card = color_card(mode)
    encoder = getattr(color, name)(Image.fromarray(card), FS, 16)
    seconds = min(40, 1 + mode.duration_s)
    samples = np.fromiter(encoder.gen_values(), np.float32, count=int(seconds * FS) - FS // 2)
    (image,) = receive(np.concatenate([np.zeros(FS // 2, np.float32), samples]))
    assert image.mode is mode
    assert image.lines > 95
    # Its pixel times are rounded, and it codes colors on the full 0-255 scale instead of
    # 16-235, so levels differ. Structure must agree.
    a = image.rgb[: image.lines].astype(float).ravel()
    b = card[: image.lines].astype(float).ravel()
    assert np.corrcoef(a, b)[0, 1] > 0.97


# -- conditions of reception ---------------------------------------------------------------------
@pytest.mark.parametrize("mode", list(MODES))
def test_clean(mode: str) -> None:
    (image,) = receive(signal(mode, None if mode == "robot36" else 45))
    assert image.mode.name == mode
    assert image.from_vis
    assert image.started_s == pytest.approx(0.5 + 0.910, abs=0.002)
    assert error(image) < 20  # (sharp edges can't pass an audio channel)
    assert abs(image.slant_ppm) < 5
    assert image.complete == (mode == "robot36")


@pytest.mark.parametrize("ppm", [-3000, -200, 1000])
def test_clock_differences_are_corrected(ppm: int) -> None:
    (image,) = receive(signal("robot36", clock_error=ppm * 1e-6))
    assert image.slant_ppm == pytest.approx(ppm, abs=20)
    assert image.complete
    assert error(image) < 22


@pytest.mark.parametrize(("noise", "limit"), [(0.1, 30), (0.5, 60)])
def test_noise(noise: float, limit: float) -> None:
    audio = signal("robot36")
    hiss = np.random.default_rng(3).standard_normal(audio.size)
    (image,) = receive(audio + noise * hiss)
    assert image.complete
    assert abs(image.slant_ppm) < 60
    assert error(image) < limit


def test_mistuned_tones() -> None:
    """As from an SSB receiver that is 60 Hz off."""
    from scipy.signal import hilbert

    audio = signal("robot36", 12)
    t = np.arange(audio.size) / FS
    shifted = np.real(hilbert(audio) * np.exp(2j * math.pi * 60 * t))
    (image,) = receive(shifted)
    assert error(image) < 30


@pytest.mark.parametrize("manual", [None, "robot36"])
def test_joining_in_the_middle(manual: str | None) -> None:
    """Without a VIS code: the mode follows from the line sync. Starts with an odd line."""
    audio = signal("robot36", header=False)
    start = FS // 2 + round(61.4 * 0.150 * FS)
    (image,) = receive(audio[start:], mode=manual)
    assert image.mode is ROBOT36
    assert not image.from_vis and not image.complete
    assert image.lines == 240 - 62
    assert error(image, first=62) < 22


def test_cut_off_picture_is_kept() -> None:
    audio = np.concatenate([signal("robot36", 20), np.zeros(5 * FS, np.float32)])
    (image,) = receive(audio)
    assert image.lines == pytest.approx((20 - 0.91) / 0.150, abs=3)
    assert not image.complete
    assert not image.rgb[image.lines :].any()
    assert error(image) < 20


def test_fading_does_not_split_a_picture() -> None:
    audio = signal("robot36").copy()
    rng = np.random.default_rng(5)
    a, b = 12 * FS, 20 * FS
    audio[a:b] = 0.5 * rng.standard_normal(b - a)
    (image,) = receive(audio)
    assert image.complete
    card = color_card(ROBOT36).astype(float)
    assert np.sqrt(np.mean((image.rgb[150:].astype(float) - card[150:]) ** 2)) < 22


def test_two_pictures_and_a_restart() -> None:
    """A new VIS code ends the picture before it."""
    cut = signal("robot36", 15)[: -FS // 2]
    images = receive(np.concatenate([cut, signal("robot36")]))
    assert [i.complete for i in images] == [False, True]
    assert images[1].id == images[0].id + 1


def test_noise_and_tones_are_not_pictures() -> None:
    rng = np.random.default_rng(7)
    t = np.arange(60 * FS) / FS
    voice = np.sin(2 * math.pi * 1200 * t) * (np.sin(2 * math.pi * 3 * t) > 0)
    assert receive(rng.standard_normal(t.size)) == []
    assert receive(voice + 0.1 * rng.standard_normal(t.size)) == []
    assert receive(np.zeros(FS)) == []


def test_unsupported_mode_is_reported() -> None:
    codes: list[int] = []
    r = SstvReceiver(FS, on_unsupported=lambda code, _: codes.append(code))
    audio = signal("robot36", 0.905).copy()
    r.process(audio)
    r.flush()
    from dataclasses import replace

    from radiokit.sstv.encoder import tones

    durations, freqs = next(tones(color_card(ROBOT36), replace(ROBOT36, vis=60)))
    f = np.repeat(freqs, np.round(durations * FS).astype(int))
    r.process(np.sin(2 * math.pi * np.cumsum(f) / FS).astype(np.float32))
    r.flush()
    assert codes == [60]


def test_live_lines_arrive_in_order() -> None:
    seen: list[tuple[int, int]] = []
    started: list[SstvImage] = []
    r = SstvReceiver(
        FS, on_start=started.append, on_lines=lambda _, first, n: seen.append((first, n))
    )
    audio = signal("robot36", 6)
    for i in range(0, audio.size, 1000):
        r.process(audio[i : i + 1000])
    assert len(started) == 1
    assert seen == [(2 * i, 2) for i in range(len(seen))]
    behind = (0.5 + 6 - 1.41) / 0.150 - 2 * len(seen)
    assert behind < 5  # lines appear within a second


def test_blocks_of_any_size_give_the_same_picture() -> None:
    audio = signal("robot36", 8)
    whole = receive(audio, block=audio.size)
    for block in (1777, 60_001):
        (image,) = receive(audio, block=block)
        assert np.array_equal(image.rgb, whole[0].rgb)
        assert (image.started_s, image.slant_ppm) == (whole[0].started_s, whole[0].slant_ppm)


# -- the decoder plugin, from IQ -----------------------------------------------------------------
def capture(seconds: float, station: SstvStation, center: float, noise: float) -> np.ndarray:
    return SyntheticSource(250e3, center, [station], noise_dbfs=noise, emulate_rtlsdr=True).capture(
        round(seconds * 250e3)
    )


def test_decodes_iq_the_same_in_any_blocks(tmp_path: Path) -> None:
    iq = capture(12, SstvStation(145.8e6, "robot36"), 145.75e6, -45)
    results = []
    for block in (iq.size, 33_333):
        d = create_decoder("sstv", 250e3, offset_hz=50e3, output=str(tmp_path / str(block)))
        found = [x for i in range(0, iq.size, block) for x in d.process(iq[i : i + block])]
        (hit,) = found + d.flush()
        file = Path(hit.fields.pop("file"))
        assert read_png_info(file)["mode"] == "Robot 36"
        hit.summary = hit.summary.split(" →")[0]
        results.append((hit.to_dict(), file.read_bytes()))
    assert results[0] == results[1]
    fields = results[0][0]["fields"]
    assert fields["mode"] == "robot36" and fields["vis"] == 8
    assert fields["lines"] == pytest.approx(11.1 / 0.150, abs=3)
    assert results[0][0]["time_s"] == pytest.approx(0.910, abs=0.005)


def test_doppler_shift_of_a_whole_pass() -> None:
    """The ISS at 145.8 MHz: from +3.4 to -3.4 kHz, fastest in the middle. Nothing follows it."""
    span = 36.0
    top, width = 3400.0, 6.0  # Hz, s

    def cycles(t: np.ndarray) -> np.ndarray:
        return -top * width * np.log(np.cosh((t - span / 2) / width))

    images: list[SstvImage] = []
    decoder = SstvDecoder(250e3, offset_hz=50e3)
    decoder.on_finish = images.append
    iq = capture(37.5, SstvStation(145.8e6, "robot36", doppler_cycles=cycles), 145.75e6, -40)
    decoder.process(iq)
    decoder.flush()
    (image,) = images
    assert image.complete
    assert error(image) < 25


def test_weak_iq_signal() -> None:
    """10 dB carrier to noise in the channel: about where FM starts to break up."""
    images: list[SstvImage] = []
    decoder = SstvDecoder(250e3, offset_hz=50e3)
    decoder.on_finish = images.append
    station = SstvStation(145.8e6, "robot36", power_dbfs=-29)
    decoder.process(capture(25, station, 145.75e6, -29 - 10 + 10 * math.log10(250 / 20)))
    decoder.flush()
    (image,) = images
    assert image.lines > 150
    assert error(image) < 60


def test_preset() -> None:
    preset = load_presets()["iss_sstv"]
    assert preset.radio.center_freq == 145.8e6
    assert preset.radio.lo_offset_hz != 0
    assert preset.demod is not None
    assert (preset.demod.mode, preset.demod.bandwidth_hz) == ("nbfm", 20e3)
    assert preset.decoder == "sstv"


# -- files and the command line ------------------------------------------------------------------
def write_wav(path: Path, audio: np.ndarray, width: int = 2, channels: int = 1) -> None:
    ints = np.repeat(np.round(audio * (2.0 ** (8 * width - 1) - 1)), channels).astype("<i4")
    if width == 1:
        raw = (ints + 128).astype(np.uint8).tobytes()
    else:
        raw = ints.view(np.uint8).reshape(-1, 4)[:, :width].tobytes()
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(FS)
        w.writeframes(raw)


@pytest.mark.parametrize(("width", "channels"), [(1, 1), (2, 2), (3, 1), (4, 1)])
def test_wav_formats(tmp_path: Path, width: int, channels: int) -> None:
    x = np.sin(np.arange(5000) / 7) * 0.9
    write_wav(tmp_path / "x.wav", x, width, channels)
    with WavReader(tmp_path / "x.wav") as wav:
        assert (wav.sample_rate, wav.frames) == (FS, 5000)
        y = np.concatenate(list(wav.blocks(size=999)))
    assert y == pytest.approx(x, abs=0.02)


def test_decode_command_reads_wav_files(tmp_path: Path) -> None:
    write_wav(tmp_path / "x.wav", signal("robot36", 6))
    run = CliRunner().invoke
    out = run(cli, ["decode", "sstv", "--file", str(tmp_path / "x.wav"), "-O",
                    f"output={tmp_path / 'pictures'}"])  # fmt: skip
    assert out.exit_code == 0, out.output
    assert "Robot 36 picture" in out.output
    (picture,) = (tmp_path / "pictures").iterdir()
    assert read_png_info(picture)["width"] == "320"
    out = run(cli, ["decode", "ook", "--file", str(tmp_path / "x.wav")])
    assert out.exit_code != 0
    assert "needs IQ" in out.output
    (tmp_path / "bad.wav").write_text("nonsense")
    out = run(cli, ["decode", "sstv", "--file", str(tmp_path / "bad.wav")])
    assert out.exit_code != 0
    assert "not a WAV file" in " ".join(out.output.split())


def test_png_details(tmp_path: Path) -> None:
    when = dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC)
    save_png(tmp_path / "x.png", color_card(ROBOT36), mode="Robot 36", time=when, note=None)
    assert read_png_info(tmp_path / "x.png") == {
        "mode": "Robot 36",
        "time": "2026-01-02T03:04:05+00:00",
        "width": "320",
        "height": "240",
    }
    assert [p.name for p in tmp_path.iterdir()] == ["x.png"]
    (tmp_path / "bad.png").write_bytes(b"\x89PNG\r\n\x1a\nxxxx")
    with pytest.raises((OSError, ValueError)):
        read_png_info(tmp_path / "bad.png")
