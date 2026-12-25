"""What echoes are taken for, and why."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pytest

from radiokit.meteors.classify import EchoKind, Judge
from radiokit.meteors.detector import EchoDetector
from radiokit.meteors.echo import Echo
from radiokit.meteors.listener import Listener
from radiokit.meteors.simulation import SimulatedEcho, echo_traffic
from radiokit.sources.synthetic import SyntheticSource
from test_meteors_detection import RATE, band, detect, noise

GRAVES_HZ = 143.05e6
BRAMS_HZ = 49.97e6


def kinds(found: Sequence[Echo], freq: float = GRAVES_HZ) -> list[EchoKind]:
    judge = Judge(freq)
    return [judge.judge(e).kind for e in found]


@pytest.mark.parametrize(
    ("echo", "kind"),
    [
        (SimulatedEcho("short", 6, 0.4, 25, shift_hz=-20), "short"),
        (SimulatedEcho("long", 6, 6.0, 30, shift_hz=15), "long"),
        (SimulatedEcho("aircraft", 6, 25.0, 22, shift_hz=60, sweep_hz=250), "moving"),
        (SimulatedEcho("satellite", 6, 9.0, 22, shift_hz=300, sweep_hz=3000), "moving"),
        (SimulatedEcho("carrier", 6, 5.0, 22, shift_hz=900), "moving"),
        (SimulatedEcho("carrier", 6, 0.5, 22, shift_hz=2500), "unclear"),
        (SimulatedEcho("lightning", 6, 0.3, 30), "interference"),
    ],
)
def test_types(rng: np.random.Generator, echo: SimulatedEcho, kind: EchoKind) -> None:
    found = detect(band(rng, echo.start_s + echo.length_s + 2, echo))
    assert kinds(found) == [kind]


@pytest.mark.parametrize("sweep_hz", [-3000.0, -900.0, 1500.0])
def test_head_echo_and_its_trail_are_one(rng: np.random.Generator, sweep_hz: float) -> None:
    (found,) = detect(
        band(
            rng,
            10,
            SimulatedEcho("head", 6.0, 0.3, 35, shift_hz=10, sweep_hz=sweep_hz),
            SimulatedEcho("short", 6.3, 0.9, 30, shift_hz=10),
        )
    )
    assert kinds([found]) == ["head"]
    assert found.start_s == pytest.approx(6.0, abs=0.06)
    assert found.end_s > 6.8
    assert found.sweep_hz == pytest.approx(sweep_hz, rel=0.3)
    assert found.shift_hz == pytest.approx(10, abs=60)


def test_head_echo_without_a_trail(rng: np.random.Generator) -> None:
    found = detect(band(rng, 10, SimulatedEcho("head", 6.0, 0.3, 35, shift_hz=100, sweep_hz=-2000)))
    assert kinds(found) == ["head"]


def test_real_lightning_is_no_meteor(rng: np.random.Generator) -> None:
    x = noise(rng, 40)
    for at in rng.uniform(5, 39, 60):  # single clicks of random strength
        x[round(at * RATE)] += 10 ** rng.uniform(0.5, 2.5)
    for at in (12.0, 27.0):  # strokes: noise that is loud for a moment
        n = round(0.12 * RATE)
        x[round(at * RATE) : round(at * RATE) + n] *= 30
    found = detect(x)
    judge = Judge(GRAVES_HZ)
    assert sum(judge.judge(e).probable_meteor for e in found) <= 1


def test_a_drifting_direct_signal_is_no_echo(rng: np.random.Generator) -> None:
    """The dongle warms up: a signal that is always there moves by 1 ppm in five minutes."""
    detector = EchoDetector()
    found: list[Echo] = []
    seconds, step = 300, 10
    drift = 143.0 / seconds
    t0 = 0.0
    while t0 < seconds:
        t = t0 + np.arange(step * RATE) / RATE
        x = noise(rng, step)
        x += (0.4 * np.exp(2j * np.pi * (50 * t + drift * t**2 / 2))).astype(np.complex64)
        found += detector.process(x)
        t0 += step
    assert len(found) <= 1


def test_echo_beside_a_direct_signal_is_found(rng: np.random.Generator) -> None:
    found = detect(
        band(
            rng,
            30,
            SimulatedEcho("carrier", 0, 60, 25),
            SimulatedEcho("short", 20, 0.6, 38, shift_hz=2),
        )
    )
    assert kinds(found) == ["short"]
    assert found[0].line_db > 6


def test_slides_are_judged_by_speed_not_frequency() -> None:
    """The same aircraft shifts a lower frequency less."""
    slide = Echo(0, 20, 20, shift_hz=0, drift_hz_s=-4, smooth=0.95)
    assert kinds([slide], BRAMS_HZ) == ["moving"]
    slower = Echo(0, 20, 20, shift_hz=0, drift_hz_s=-2, smooth=0.95)
    assert kinds([slower], GRAVES_HZ) == ["long"]


def test_learns_how_wrong_the_frequency_is() -> None:
    judge = Judge(GRAVES_HZ)
    wrong = Echo(0, 0.4, 20, shift_hz=350)
    assert judge.usual_shift_hz is None
    for _ in range(Judge.ENOUGH):
        assert judge.judge(wrong).kind == "short"
    assert judge.usual_shift_hz == 350
    assert judge.judge(Echo(0, 0.4, 20, shift_hz=10)).kind == "unclear"


def test_notices_when_the_frequency_was_corrected() -> None:
    judge = Judge(GRAVES_HZ)
    for _ in range(50):
        judge.judge(Echo(0, 0.4, 20, shift_hz=290))
    now = [judge.judge(Echo(0, 0.4, 20, shift_hz=s)).kind for s in (0, 5, -8, 2, 9, 0, -3, 4, 1)]
    assert now == ["unclear"] * 7 + ["short"] * 2
    assert judge.usual_shift_hz == pytest.approx(1, abs=3)


def test_other_signals_do_not_move_the_usual_frequency() -> None:
    judge = Judge(GRAVES_HZ)
    for _ in range(50):
        judge.judge(Echo(0, 0.4, 20, shift_hz=0))
    for k in range(40):  # scattered, or further away than the receiver can be wrong
        judge.judge(Echo(0, 0.4, 20, shift_hz=(-400, 200, 400)[k % 3]))
        judge.judge(Echo(0, 0.4, 20, shift_hz=900))
    for _ in range(7):  # and seven at one place aren't enough while there are trails
        judge.judge(Echo(0, 0.4, 20, shift_hz=300))
    judge.judge(Echo(0, 0.4, 20, shift_hz=0))
    judge.judge(Echo(0, 0.4, 20, shift_hz=300))
    assert judge.usual_shift_hz == 0


@pytest.mark.parametrize(
    ("echo", "kind", "reason"),
    [
        (Echo(0, 0.5, 20, 0, at_once=7), "interference", "7 frequencies"),
        (Echo(0, 0.5, 20, 0, disturbed=0.8), "interference", "whole band"),
        (Echo(0, 151, 20, 0), "interference", "didn't end"),
        (Echo(0, 0.5, 20, 0, overloaded=True), "unclear", "overloaded"),
        (Echo(0, 0.02, 20, 0), "unclear", "short"),
        (Echo(0, 110, 20, 0), "unclear", "Longer"),
        (Echo(0, 5, 20, 0, line_db=12), "unclear", "steady signal"),
        (Echo(0, 3, 20, 0, width_hz=400), "unclear", "wider"),
        (Echo(0, 0.5, 20, 0, decay_db_s=31.4), "short", "31 dB per second"),
    ],
)
def test_reasons(echo: Echo, kind: EchoKind, reason: str) -> None:
    verdict = Judge(GRAVES_HZ).judge(echo)
    assert verdict.kind == kind
    assert reason in verdict.reason


def listen(source: SyntheticSource, seconds: float, listener: Listener) -> list[Echo]:
    found: list[Echo] = []
    for block in source.stream(16_384):
        found += listener.process(block)
        if listener.received_s >= seconds:
            break
    return found + listener.flush()


def test_the_simulated_two_minutes() -> None:
    """Everything the simulated radio sends is found once and taken for what it is."""
    source = SyntheticSource(
        256e3, GRAVES_HZ - 60e3, [echo_traffic(GRAVES_HZ)], noise_dbfs=-42, emulate_rtlsdr=True
    )
    found = listen(source, 118, Listener(256e3, 60e3))
    judged = sorted((round(e.start_s), kind) for e, kind in zip(found, kinds(found), strict=True))
    assert judged == [
        (6, "short"), (11, "short"), (15, "long"), (26, "head"), (33, "short"),
        (41, "moving"), (52, "short"), (78, "moving"), (94, "interference"), (99, "long"),
        (113, "short"),
    ]  # fmt: skip


def test_overload_is_noted() -> None:
    source = SyntheticSource(256e3, GRAVES_HZ - 60e3, [echo_traffic(GRAVES_HZ)], noise_dbfs=-42)
    listener = Listener(256e3, 60e3)
    found: list[Echo] = []
    for block in source.stream(16_384):
        if 6.0 < listener.received_s < 6.3:
            block = block + np.float32(1.0)
        found += listener.process(block)
        if listener.received_s > 12:
            break
    assert found[0].overloaded


class TestBroadcast:
    FREQ = 91.2e6

    def source(self, seed: int = 0) -> SyntheticSource:
        traffic = echo_traffic(self.FREQ, "fm")
        return SyntheticSource(
            256e3, self.FREQ - 60e3, [traffic], noise_dbfs=-42, emulate_rtlsdr=True, seed=seed
        )

    def test_finds_a_distant_station(self) -> None:
        listener = Listener(256e3, 60e3, "fm")
        found = listen(self.source(), 118, listener)
        judge = Judge(self.FREQ, "fm")
        judged = [(round(e.start_s), judge.judge(e).kind) for e in found]
        assert {at for at, _ in judged} >= {6, 15, 26, 33, 52, 99}
        assert 94 not in {at for at, kind in judged if kind in ("short", "long")}
        assert all(e.shift_hz is None for e in found)
        assert listener.detector.ready and listener.detector.noise_db is not None

    def test_plain_noise_gives_no_echoes(self) -> None:
        source = SyntheticSource(256e3, self.FREQ, noise_dbfs=-42)
        assert not listen(source, 120, Listener(256e3, 60e3, "fm"))

    def test_lost_samples(self) -> None:
        listener = Listener(256e3, 60e3, "fm")
        source = self.source()
        listener.process(source.capture(round(7 * 256e3)))
        listener.skip(round(5 * 256e3))
        source.capture(round(5 * 256e3))
        found = listener.process(source.capture(round(8 * 256e3)))
        assert [round(e.start_s) for e in found] == [15]

    def test_says_that_it_is_less_certain(self) -> None:
        judge = Judge(self.FREQ, "fm")
        assert "can't be measured" in judge.judge(Echo(0, 0.5, 40)).reason
        assert judge.judge(Echo(0, 30, 40)).kind == "unclear"
        assert judge.judge(Echo(0, 0.05, 40)).kind == "unclear"
