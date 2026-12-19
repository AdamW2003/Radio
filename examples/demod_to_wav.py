#!/usr/bin/env python3
"""Demodulate a recording to a WAV file, using the library directly (no CLI).

    uv run python examples/demod_to_wav.py                                  # bundled sample
    uv run python examples/demod_to_wav.py out/fm_station.sigmf-meta --deemph 75

The pipeline is: FileSource → WbfmDemod → WavSink, streamed block by block.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from radiokit.demod import make_demodulator
from radiokit.sinks import WavSink
from radiokit.sources import FileSource

SAMPLE = Path(__file__).resolve().parents[1] / "data/samples/fm_broadcast_synthetic.sigmf-meta"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("recording", nargs="?", default=str(SAMPLE))
    ap.add_argument("--mode", default="wbfm", help="wbfm, nbfm, am, usb, lsb")
    ap.add_argument("--deemph", type=float, default=50.0, help="µs (50 EU / 75 US)")
    ap.add_argument("--offset", type=float, default=0.0, help="Hz from the recording center")
    ap.add_argument("-o", "--output", default="out/demod.wav")
    args = ap.parse_args()

    with FileSource(args.recording) as src:
        demod = make_demodulator(
            args.mode, src.sample_rate, offset_hz=args.offset, deemphasis_us=args.deemph
        )
        print(
            f"{src.recording.data_path.name}: {src.sample_rate / 1e3:g} kS/s → "
            f"channel {demod.channel_rate / 1e3:g} kS/s → audio {demod.output_rate:g} Hz"
        )
        with WavSink(args.output, round(demod.output_rate)) as wav:
            for block in src.stream(65_536):
                wav.write(demod.process(block))
    print(f"wrote {args.output} ({wav.frames_written / demod.output_rate:.2f} s)")


if __name__ == "__main__":
    main()
