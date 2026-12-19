#!/usr/bin/env python3
"""Record 10 s of an FM broadcast station to SigMF.

    uv run python examples/record_fm.py --freq 100.1M            # needs the dongle
    uv run python examples/record_fm.py --freq 100.1M --simulate # virtual radio

The same thing from the CLI:  radio record --preset fm_broadcast --freq 100.1M -t 10s
"""

from __future__ import annotations

import argparse

from radiokit.pipeline import run_pipeline
from radiokit.sinks import SigMFRecorder
from radiokit.sources import RtlSdrSource, SyntheticSource, default_scene
from radiokit.units import parse_duration, parse_freq


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--freq", default="100.1M", help="station frequency (default 100.1M)")
    ap.add_argument("--duration", default="10s")
    ap.add_argument("--gain", default="auto", help="dB or 'auto'")
    ap.add_argument("-o", "--output", default="out/fm_station")
    ap.add_argument("--simulate", action="store_true", help="use a virtual radio")
    args = ap.parse_args()

    freq = parse_freq(args.freq)
    rate = 2.4e6  # whole station plus neighbours; WBFM demod decimates to 240 kS/s
    if args.simulate:
        source = SyntheticSource(rate, freq, default_scene(), noise_dbfs=-42, emulate_rtlsdr=True)
    else:
        gain = args.gain if args.gain == "auto" else float(args.gain)
        source = RtlSdrSource(freq, rate, gain=gain)

    with source:  # opens the dongle; always closed again (even on Ctrl+C)
        recorder = SigMFRecorder.from_source_info(
            args.output, source.info(), description="FM broadcast example", overwrite=True
        )
        result = run_pipeline(source, [recorder], duration_s=parse_duration(args.duration))

    print(f"wrote {recorder.meta_path} and {recorder.data_path}")
    print(f"{result.samples:,} samples, {result.dropped_samples:,} dropped")


if __name__ == "__main__":
    main()
