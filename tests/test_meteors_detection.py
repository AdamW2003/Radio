"""Detection of meteor echoes, with simulated signals only.

The hours of noise and the hundreds of echoes that back the claims in the documentation are in the
test marked ``slow``; the others use fewer.
"""

from __future__ import annotations

import numpy as np
import pytest

from radiokit.dsp.types import ComplexArray
from radiokit.meteors.channel import LISTEN_RATE, NARROW_RATE, OFFSET_HZ, NarrowBand
from radiokit.meteors.clock import StreamClock
from radiokit.meteors.detector import EchoDetector
from radiokit.meteors.echo import Echo
from radiokit.meteors.listener import Listener
from radiokit.meteors.simulation import SimulatedEcho, amplitude_for

RATE = round(NARROW_RATE)
#: Noise power in 1 Hz for noise of power 1 in the narrow band.
NOISE_DB_HZ = -10 * np.log10(RATE)


def noise(rng: np.random.Generator, seconds: float) -> ComplexArray:
    n = round(seconds * RATE)
    return (rng.standard_normal(2 * n) * np.sqrt(0.5)).view(np.complex128).astype(np.complex64)


def band(rng: np.random.Generator, seconds: float, *echoes: SimulatedEcho) -> ComplexArray:
    """The narrow band with noise and these echoes."""
    x = noise(rng, seconds)
    t = np.arange(x.size) / RATE
    for echo in echoes:
        x += (amplitude_for(echo.strength_db, NOISE_DB_HZ) * echo.signal(t)).astype(np.complex64)
    return x


def detect(x: ComplexArray) -> list[Echo]:
    detector = EchoDetector()
    return detector.process(x) + detector.flush()


def found_at(
    rng: np.random.Generator, strength_db: float, length_s: float, count: int
) -> tuple[float, int]:
    """The part of ``count`` echoes that is found, and how many others were reported."""
    detector = EchoDetector()
    detector.process(noise(rng, 5))
    found = others = 0
    for _ in range(count):
        shift = rng.uniform(-400, 400)
        echo = SimulatedEcho("carrier", rng.uniform(0.6, 0.9), length_s, strength_db, shift)
        reported = detector.process(band(rng, 3 + length_s, echo))
        right = [e for e in reported if abs(e.shift_hz - shift) < 40]
        found += bool(right)
        others += len(reported) - min(len(right), 1)
    return found / count, others


@pytest.mark.parametrize(
    ("strength_db", "length_s"), [(10, 0.2), (10, 0.5), (10, 5.0), (13, 0.1), (20, 0.1), (45, 1.0)]
)
def test_finds_echoes_of_10_db_from_a_fifth_of_a_second(
    rng: np.random.Generator, strength_db: float, length_s: float
) -> None:
    rate, others = found_at(rng, strength_db, length_s, 40)
    assert rate >= 0.9  # the target of 0.95 needs more echoes to test, see below
    assert others <= 1


@pytest.mark.slow
@pytest.mark.parametrize(("strength_db", "length_s"), [(10, 0.2), (13, 0.1), (8, 0.5)])
def test_finds_95_percent(rng: np.random.Generator, strength_db: float, length_s: float) -> None:
    rate, _ = found_at(rng, strength_db, length_s, 200)
    assert rate >= 0.94  # 0.95, with a little room for chance


def test_plain_noise_gives_no_echoes(rng: np.random.Generator) -> None:
    detector = EchoDetector()
    found = [e for _ in range(60) for e in detector.process(noise(rng, 10))]
    assert len(found) <= 1  # in ten minutes; long measurements gave 0.1 per hour


def test_measures_what_was_sent(rng: np.random.Generator) -> None:
    echo = SimulatedEcho("carrier", 5.0, 2.0, 25, shift_hz=-123)
    (found,) = detect(band(rng, 9, echo))
    assert found.start_s == pytest.approx(5.0, abs=0.03)
    assert found.length_s == pytest.approx(2.0, abs=0.06)
    assert found.peak_db == pytest.approx(25, abs=2)
    assert found.shift_hz == pytest.approx(-123, abs=2)
    assert found.drift_hz_s == pytest.approx(0, abs=2)
    assert found.width_hz < 10
    assert found.decay_db_s is None
    assert len(found.curve) <= 100
    assert max(found.curve) == pytest.approx(found.peak_db, abs=1)


def test_measures_an_even_decay(rng: np.random.Generator) -> None:
    (found,) = detect(band(rng, 9, SimulatedEcho("short", 5.0, 1.0, 35)))
    assert found.decay_db_s == pytest.approx(20, abs=4)  # to a hundredth in one second


def test_follows_a_changing_frequency(rng: np.random.Generator) -> None:
    sweep = SimulatedEcho("satellite", 5.0, 10.0, 22, shift_hz=200, sweep_hz=2500)
    (found,) = detect(band(rng, 18, sweep))
    assert found.length_s > 7
    assert found.drift_hz_s is not None and found.drift_hz_s < -100


def test_tells_overlapping_echoes_apart(rng: np.random.Generator) -> None:
    found = detect(
        band(
            rng,
            12,
            SimulatedEcho("carrier", 5.0, 4.0, 25, shift_hz=0),
            SimulatedEcho("carrier", 6.0, 0.5, 25, shift_hz=400),
        )
    )
    assert sorted(round(e.shift_hz, -1) for e in found) == [0, 400]


def test_a_steady_signal_is_not_an_echo_and_does_not_hide_one(rng: np.random.Generator) -> None:
    found = detect(
        band(
            rng,
            30,
            SimulatedEcho("carrier", 0.0, 60.0, 30, shift_hz=50),
            SimulatedEcho("short", 20.0, 0.5, 25, shift_hz=-60),
        )
    )
    assert [round(e.shift_hz, -1) for e in found] == [-60]


def test_a_signal_that_stays_becomes_part_of_the_noise(rng: np.random.Generator) -> None:
    detector = EchoDetector()
    detector.process(noise(rng, 5))
    found = []
    for i in range(40):  # ten seconds each, of one signal that goes on
        signal = SimulatedEcho("carrier", -10.0 * i, 1000.0, 25, shift_hz=80)
        found += detector.process(band(rng, 10, signal))
    assert len(found) == 1
    assert found[0].length_s >= 149


def test_lost_samples_end_an_echo_and_keep_the_time(rng: np.random.Generator) -> None:
    detector = EchoDetector()
    found = detector.process(band(rng, 8, SimulatedEcho("carrier", 6.0, 60.0, 25)))
    assert not found
    found = detector.skip(10 * RATE)
    assert len(found) == 1
    assert found[0].end_s <= 8.05
    assert detector.position_s == pytest.approx(18)
    later = detector.process(band(rng, 4, SimulatedEcho("carrier", 2.0, 0.5, 25)))
    assert later[0].start_s == pytest.approx(20.0, abs=0.05)


def test_blocks_of_any_size_give_the_same_echoes(rng: np.random.Generator) -> None:
    x = band(rng, 12, SimulatedEcho("short", 6.0, 0.5, 25), SimulatedEcho("long", 7.5, 2.0, 25))
    detector = EchoDetector()
    pieces = [e for part in np.array_split(x, 91) for e in detector.process(part)]
    assert pieces + detector.flush() == detect(x)


def test_noise_that_grows_is_learned(rng: np.random.Generator) -> None:
    detector = EchoDetector()
    detector.process(noise(rng, 10))
    before = detector.noise_db
    found = detector.process(3 * noise(rng, 40))
    assert before is not None and detector.noise_db is not None
    assert detector.noise_db - before == pytest.approx(9.5, abs=1)
    assert len(found) <= 1


def test_listener_finds_echoes_beside_the_dc_spike(rng: np.random.Generator) -> None:
    n = round(8 * LISTEN_RATE)
    t = np.arange(n) / LISTEN_RATE
    power = 10 ** (-42 / 10)
    x = (rng.standard_normal(2 * n) * np.sqrt(power / 2)).view(np.complex128) + 0.02
    echo = SimulatedEcho("short", 5.0, 0.6, 25, shift_hz=30)
    x += amplitude_for(25) * echo.signal(t) * np.exp(2j * np.pi * OFFSET_HZ * t)
    listener = Listener(LISTEN_RATE, OFFSET_HZ)
    found = [e for b in np.array_split(x.astype(np.complex64), 50) for e in listener.process(b)]
    found += listener.flush()
    assert [round(e.shift_hz) for e in found] == [pytest.approx(30, abs=2)]
    assert found[0].start_s == pytest.approx(5.0, abs=0.03)
    assert listener.received_s == pytest.approx(8)


def test_narrow_band_needs_a_suitable_source() -> None:
    with pytest.raises(ValueError, match="multiple of 16"):
        NarrowBand(250e3)
    with pytest.raises(ValueError, match="outside"):
        NarrowBand(LISTEN_RATE, 125e3)
    assert NarrowBand(NARROW_RATE, 0).factor == 1


def test_clock_uses_the_block_that_was_least_late() -> None:
    clock = StreamClock(recent_s=10)
    with pytest.raises(ValueError):
        clock.time_of(0)
    for second, late in enumerate([0.5, 0.1, 0.9, 0.3]):
        clock.arrived(second, 1000 + second + late)
    assert clock.time_of(2) == pytest.approx(1002.1)
    for second in range(4, 30):  # the computer's clock was corrected by 2 s
        clock.arrived(second, 1002.2 + second)
    assert clock.time_of(29) == pytest.approx(1031.2)
