#!/usr/bin/env python3
"""Run the example OOK decoder on the bundled 433.92 MHz sample recording.

    uv run python examples/run_decoder.py
    uv run python examples/run_decoder.py my_433.sigmf-meta --bandwidth 200e3

CLI equivalent:  radio decode ook --file data/samples/ism433_ook_synthetic.sigmf-meta
"""

from __future__ import annotations

import argparse
from pathlib import Path

from radiokit.decoders import create_decoder
from radiokit.pipeline import DecoderSink, run_pipeline
from radiokit.sources import FileSource

SAMPLE = Path(__file__).resolve().parents[1] / "data/samples/ism433_ook_synthetic.sigmf-meta"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("recording", nargs="?", default=str(SAMPLE))
    ap.add_argument("--decoder", default="ook")
    ap.add_argument("--bandwidth", type=float, default=None, help="channel filter (Hz)")
    args = ap.parse_args()

    source = FileSource(args.recording)
    options = {"bandwidth_hz": args.bandwidth} if args.bandwidth else {}
    decoder = create_decoder(args.decoder, source.sample_rate, **options)
    sink = DecoderSink(decoder, on_detection=lambda d: print(f"{d.time_s:8.4f}s  {d.summary}"))
    run_pipeline(source, [sink])
    print(f"{len(sink.detections)} packet(s)")


if __name__ == "__main__":
    main()
