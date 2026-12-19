#!/usr/bin/env python3
"""Consume a source with asyncio (e.g. to combine radio data with network I/O).

Prints the power of each block for 2 seconds.

    uv run python examples/async_stream.py --simulate
    uv run python examples/async_stream.py --freq 100.1M     # with the dongle
"""

from __future__ import annotations

import argparse
import asyncio

from radiokit.dsp import power_dbfs
from radiokit.sources import RtlSdrSource, SampleSource, SyntheticSource, default_scene
from radiokit.units import parse_freq


async def monitor(source: SampleSource, seconds: float) -> None:
    received = 0
    async for block in source.astream(block_size=131_072):
        received += block.size
        print(f"t={received / source.sample_rate:5.2f}s  power {power_dbfs(block):6.1f} dBFS")
        if received >= seconds * source.sample_rate:
            break  # leaving the loop stops the background reader


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--freq", default="100.1M")
    ap.add_argument("--simulate", action="store_true")
    args = ap.parse_args()
    f = parse_freq(args.freq)
    source: SampleSource = (
        SyntheticSource(1.024e6, f, default_scene(), realtime=True, emulate_rtlsdr=True)
        if args.simulate
        else RtlSdrSource(f, 1.024e6, gain=20)
    )
    with source:
        asyncio.run(monitor(source, 2.0))


if __name__ == "__main__":
    main()
