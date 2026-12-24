"""Signal detection, scanner, spectrum analysis and plotting (headless)."""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest

from conftest import SAMPLES_DIR
from radiokit.analysis import (
    analyze_source,
    detect_signals,
    find_transmissions,
    scan,
    scan_centers,
    slice_spectrum,
    suppress_dc,
)
from radiokit.dsp import psd
from radiokit.sources import FileSource, FmTone, SyntheticSource, Tone, default_scene
from radiokit.viz import plot_scan, plot_spectrum, plot_spectrum_and_waterfall, save_or_show


def test_detect_signals_regions() -> None:
    f = np.arange(1000, dtype=float) * 1e3
    p = np.full(1000, -80.0)
    p[100:150] = -40  # wide signal with a notch in the middle (should merge)
    p[124:126] = -75
    p[600] = -50  # narrow carrier
    p[800] = -75  # below threshold
    sigs = detect_signals(f, p, threshold_db=10)
    assert len(sigs) == 2
    assert sigs[0].bandwidth_hz == pytest.approx(50e3)
    assert sigs[0].snr_db == pytest.approx(40)
    assert sigs[1].freq_hz == 600e3
    assert detect_signals(f, p, threshold_db=10, min_bandwidth_hz=10e3) == sigs[:1]
    assert detect_signals(f, np.full(1000, -80.0)) == []


def test_suppress_dc() -> None:
    p = np.full(64, -80.0)
    p[32] = -20
    out = suppress_dc(p, 2)
    assert out[32] == pytest.approx(-80) and p[32] == -20


def test_scan_centers() -> None:
    c = scan_centers(88e6, 108e6, 2e6)
    assert len(c) == 10 and c[0] == 89e6 and c[-1] == 107e6
    with pytest.raises(ValueError):
        scan_centers(10, 5, 1)


def test_scan_finds_every_station_once() -> None:
    src = SyntheticSource(2.4e6, 88e6, default_scene(), noise_dbfs=-42, emulate_rtlsdr=True)
    res = scan(src, 88e6, 108e6, 2e6, nfft=1024, averages=16)
    found = sorted(round(s.center_hz / 1e5) / 10 for s in res.signals)
    assert found == [88.5, 94.9, 99.5, 100.1, 104.3]
    assert res.freqs[0] >= 88e6 and res.freqs[-1] <= 108e6
    assert np.all(np.diff(res.freqs) > 0)  # stitched without overlap
    assert len(res.centers) == 10


def test_scan_no_false_dc_spikes() -> None:
    src = SyntheticSource(2.4e6, 50e6, [], noise_dbfs=-42, emulate_rtlsdr=True)
    assert scan(src, 50e6, 60e6, averages=16).signals == []


def test_slice_spectrum_keeps_the_middle_without_the_spike() -> None:
    tone = Tone(100.9e6, -30)
    src = SyntheticSource(2.4e6, 100e6, [tone], -42, emulate_rtlsdr=True, dc_offset=0.2)
    part = slice_spectrum(psd(src.generate(64 * 2048), 2.4e6, 2048), 100e6, 1.6e6)
    assert part.freqs[0] == pytest.approx(99.2e6, abs=1200)
    assert part.freqs[-1] == pytest.approx(100.8e6, abs=1200)
    assert part.power_db.max() < part.noise_floor_db + 4


def test_transmissions_are_separated_where_there_is_a_dip() -> None:
    freqs = 1e6 + np.arange(400) * 500.0

    def bump(center: float, width: float, db: float) -> np.ndarray:
        return 10 ** (db / 10) * (np.abs(freqs - center) <= width / 2)

    def found(*bumps: np.ndarray) -> list[float]:
        level = 10 * np.log10(1e-9 + sum(bumps))
        got = find_transmissions(
            freqs, level, -90, threshold_db=10, merge_gap_hz=6e3, spacing_hz=12.5e3
        )
        assert [t.peak_db for t in got] == sorted((t.peak_db for t in got), reverse=True)
        return sorted(t.freq_hz for t in got)

    assert found() == []
    assert found(bump(1.05e6, 8e3, -30), bump(1.0625e6, 8e3, -40)) == pytest.approx(
        [1.05e6, 1.0625e6]
    )
    # The outer parts of a signal aren't signals, nor are the ups and downs of a wide one.
    assert found(bump(1.05e6, 6e3, -30), bump(1.058e6, 500, -60)) == pytest.approx([1.05e6], abs=20)
    assert found(bump(1.1e6, 100e3, -30), bump(1.12e6, 20e3, -32)) == pytest.approx(
        [1.1e6], abs=5e3
    )


def test_scan_rejects_bad_step() -> None:
    with pytest.raises(ValueError):
        scan(SyntheticSource(1e6, 1e8), 100e6, 110e6, step=2e6)


def test_analyze_file() -> None:
    rep = analyze_source(FileSource(SAMPLES_DIR / "ism433_ook_synthetic.sigmf-meta"), nfft=256)
    assert rep.samples == 75_000
    assert rep.spectrum.peak()[0] == pytest.approx(433.97e6, abs=2e3)
    assert rep.waterfall.power_db.shape[1] == 256
    assert rep.clipped_fraction == 0.0


def test_clipping_reported() -> None:
    src = SyntheticSource(1e6, 1e8, [Tone(1e8 + 1e5, 6)], num_samples=50_000, emulate_rtlsdr=True)
    assert analyze_source(src, nfft=256).clipped_fraction > 0.5


def test_static_plots(tmp_path: Path) -> None:
    src = SyntheticSource(1.024e6, 100e6, [FmTone(100.2e6)], num_samples=200_000)
    rep = analyze_source(src, nfft=512)
    sigs = detect_signals(rep.spectrum)
    save_or_show(plot_spectrum_and_waterfall(rep.spectrum, rep.waterfall, sigs, "t"),
                 tmp_path / "a.png")  # fmt: skip
    save_or_show(plot_spectrum(psd(src.capture(4096), 1.024e6)), tmp_path / "b.svg")
    res = scan(SyntheticSource(2.4e6, 88e6, default_scene()), 99e6, 101e6, averages=4)
    save_or_show(plot_scan(res), tmp_path / "c.png")
    for name in ("a.png", "b.svg", "c.png"):
        assert (tmp_path / name).stat().st_size > 1000


def test_live_view_updates_headless() -> None:
    import matplotlib.pyplot as plt

    from radiokit.viz.live import LiveSpectrum

    src = SyntheticSource(1.024e6, 100e6, [FmTone(100.1e6)], num_samples=400_000)
    live = LiveSpectrum(src, nfft=512, rows_per_s=50)
    fig, update = live.build()
    reader = live.start_reader()
    reader.join(timeout=10)
    assert live._ended and live._error is None
    line, img, _ = update(0)
    data = img.get_array()
    assert np.isfinite(np.asarray(data)[0]).all()  # newest row filled
    assert np.isfinite(line.get_ydata()).all()
    plt.close(fig)
    time.sleep(0)  # nothing left running
