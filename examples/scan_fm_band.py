#!/usr/bin/env python3
"""Sweep the FM broadcast band (88-108 MHz) and list the stations above the noise floor.

uv run python examples/scan_fm_band.py              # needs the dongle
uv run python examples/scan_fm_band.py --simulate   # virtual radio
"""

from __future__ import annotations

import argparse

import matplotlib

matplotlib.use("Agg")

from radiokit.analysis import scan
from radiokit.sources import RtlSdrSource, SyntheticSource, default_scene
from radiokit.viz import plot_scan, save_or_show


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--gain", type=float, default=20.0, help="manual gain for comparable levels")
    ap.add_argument("--simulate", action="store_true")
    ap.add_argument("-o", "--output", default="out/fm_scan.png")
    args = ap.parse_args()

    rate = 2.4e6
    if args.simulate:
        source = SyntheticSource(rate, 88e6, default_scene(), noise_dbfs=-42, emulate_rtlsdr=True)
    else:
        source = RtlSdrSource(88e6, rate, gain=args.gain)

    with source:
        result = scan(
            source,
            88e6,
            108e6,
            step=2e6,
            nfft=1024,
            averages=32,
            threshold_db=10,
            progress=lambda i, n, fc: print(f"\r{i + 1}/{n} {fc / 1e6:.1f} MHz", end=""),
        )
    print()
    for s in result.signals:
        print(
            f"{s.center_hz / 1e6:7.2f} MHz  SNR {s.snr_db:5.1f} dB  "
            f"BW {s.bandwidth_hz / 1e3:.0f} kHz"
        )
    save_or_show(plot_scan(result), args.output)
    print(f"wrote {args.output}")


if __name__ == "__main__":
    main()
