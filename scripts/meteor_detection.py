"""Measure how well simulated meteor echoes are found, for the table in docs/meteors.md.

    uv run python scripts/meteor_detection.py [--echoes 300] [--hours 40]

Uses all processors but two for about a minute. Real echoes fade and flicker, so this says how
sensitive the detector is, and nothing about how many meteors a real antenna receives.
"""

from __future__ import annotations

import argparse
import os
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from radiokit.dsp.types import ComplexArray
from radiokit.meteors.channel import NARROW_RATE
from radiokit.meteors.detector import EchoDetector
from radiokit.meteors.simulation import SimulatedEcho, amplitude_for

RATE = round(NARROW_RATE)
STRENGTHS_DB = (6, 8, 10, 13, 16, 20)
LENGTHS_S = (0.1, 0.2, 0.5, 2.0, 10.0)


def noise(rng: np.random.Generator, seconds: float) -> ComplexArray:
    n = round(seconds * RATE)
    return (rng.standard_normal(2 * n) * np.sqrt(0.5)).view(np.complex128).astype(np.complex64)


def found(job: tuple[int, float, int]) -> float:
    """The part of the echoes with this strength and length that is found."""
    strength_db, length_s, count = job
    rng = np.random.default_rng(round(1000 * strength_db + 10 * length_s))
    detector = EchoDetector()
    detector.process(noise(rng, 5))
    hits = 0
    for _ in range(count):
        shift = rng.uniform(-400, 400)
        echo = SimulatedEcho("carrier", rng.uniform(0.6, 0.9), length_s, strength_db, shift)
        x = noise(rng, 3 + length_s)
        t = np.arange(x.size) / RATE
        amplitude = amplitude_for(strength_db, -10 * np.log10(RATE))
        x += (amplitude * echo.signal(t)).astype(np.complex64)
        hits += any(abs((e.shift_hz or 0) - shift) < 40 for e in detector.process(x))
    return hits / count


def false_echoes(job: tuple[int, float]) -> int:
    """Echoes reported in so many hours of plain noise."""
    seed, hours = job
    rng = np.random.default_rng(seed)
    detector = EchoDetector()
    return sum(len(detector.process(noise(rng, 10))) for _ in range(round(hours * 360)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--echoes", type=int, default=300, help="echoes per strength and length")
    parser.add_argument("--hours", type=float, default=40, help="hours of plain noise")
    args = parser.parse_args()
    jobs = [(s, length, args.echoes) for s in STRENGTHS_DB for length in LENGTHS_S]
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 4) - 2)) as pool:
        rates = pool.map(found, jobs)
        false = pool.map(false_echoes, [(seed, args.hours / 40) for seed in range(40)])
        print("| Strength | " + " | ".join(f"{length:g} s" for length in LENGTHS_S) + " |")
        print("|---|" + "---|" * len(LENGTHS_S))
        for strength in STRENGTHS_DB:
            row = [f"{100 * next(rates):.0f}%" for _ in LENGTHS_S]
            print(f"| {strength} dB | " + " | ".join(row) + " |")
        total = sum(false)
    print(f"\n{total} false echoes in {args.hours:g} hours of noise: {total / args.hours:.2f}/hour")


if __name__ == "__main__":
    main()
