#!/usr/bin/env python3
"""Plot the spectrum + waterfall of a recording and list the signals in it.

uv run python examples/waterfall_from_file.py                 # bundled 433 MHz sample
uv run python examples/waterfall_from_file.py my.sigmf-meta -o out/wf.png
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # write files; no window needed

from radiokit.analysis import analyze_source, detect_signals, suppress_dc
from radiokit.sources import FileSource
from radiokit.viz import plot_spectrum_and_waterfall, save_or_show

SAMPLE = Path(__file__).resolve().parents[1] / "data/samples/ism433_ook_synthetic.sigmf-meta"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("recording", nargs="?", default=str(SAMPLE))
    ap.add_argument("--nfft", type=int, default=256)
    ap.add_argument("-o", "--output", default="out/waterfall.png")
    args = ap.parse_args()

    report = analyze_source(FileSource(args.recording), nfft=args.nfft)
    spec = report.spectrum
    signals = detect_signals(spec.freqs, suppress_dc(spec.power_db), threshold_db=10)
    for s in signals:
        print(
            f"{s.center_hz / 1e6:.4f} MHz  {s.peak_db:6.1f} dBFS  SNR {s.snr_db:4.1f} dB  "
            f"BW {s.bandwidth_hz / 1e3:.1f} kHz"
        )
    fig = plot_spectrum_and_waterfall(spec, report.waterfall, signals, Path(args.recording).name)
    save_or_show(fig, args.output)
    print(f"wrote {args.output}")


if __name__ == "__main__":
    main()
