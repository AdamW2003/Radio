"""The scanner in the browser interface: finding and counting signals, retuning and restoring."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")

from fake_rtlsdr import FakeRtlSdr
from radiokit.analysis import detect_signals, scan, suppress_dc
from radiokit.dsp import psd
from radiokit.dsp.types import ComplexArray
from radiokit.server.aircraft import AircraftService
from radiokit.server.config import SourceConfig, build_source
from radiokit.server.engine import Engine, EngineError, PassTarget
from radiokit.server.hub import Hub
from radiokit.server.protocol import ListenTo, Scan, parse_command
from radiokit.server.receiver import ReceiverSettings
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.scan import ScanService
from radiokit.server.scanplan import (
    BANDS,
    SCAN_RATE,
    ScanBand,
    ScanPlan,
    Sweep,
    custom_band,
)
from radiokit.server.workers import IqBlock
from radiokit.sinks import SigMFRecorder
from radiokit.sources import AmTone, FmTone, RtlSdrSource, SyntheticSource, Tone
from radiokit.sources.base import SampleSource
from radiokit.sources.synthetic import Emitter, Intermittent, default_scene
from test_server_aircraft import AircraftRecorder, Clock
from test_server_engine import decode, wait_for
from test_server_web import port, request, static, until, ws

__all__ = ["port", "static"]  # fixtures

AIRBAND, FM_BAND, PMR = BANDS["airband"], BANDS["fm"], BANDS["pmr446"]
BLOCK = 32_768
STEP = 25e3 / 3

FM = SourceConfig(kind="simulated", center_freq=100.35e6, sample_rate=2.048e6, gain=30)
STATION = ReceiverSettings(freq=100.1e6, mode="wbfm", squelch_db=-70)


# -- channels and slices -------------------------------------------------------------------------
@pytest.mark.parametrize("band", BANDS.values(), ids=lambda b: b.id)
def test_every_channel_belongs_to_one_slice(band: ScanBand) -> None:
    plan = ScanPlan(band)
    assert [k for s in plan.slices for k in range(s.first, s.end)] == list(range(band.count))
    assert band.start <= band.freq(0) and band.freq(band.count - 1) <= band.stop
    assert band.freq(band.count - 1) + band.spacing > band.stop - 1  # up to the end
    for s in plan.slices:
        # All of it is received, with room to see the signals at its edges whole.
        assert s.center - s.lower + band.margin_hz <= 0.45 * SCAN_RATE
        assert s.upper - s.center + band.margin_hz <= 0.45 * SCAN_RATE
        # The spike is between two channels, or outside.
        off = (s.center - band.first) / band.spacing % 1
        assert plan.continuous or off == pytest.approx(0.5, abs=1e-3)
    assert plan.continuous == (band.id == "pmr446")


def test_channels_are_real_frequencies() -> None:
    assert [AIRBAND.freq(k) for k in range(4)] == [118e6, 118008333, 118016667, 118025e3]
    assert BANDS["marine"].freq(0) == 156.025e6
    assert (PMR.freq(0), PMR.freq(15)) == (446.00625e6, 446.19375e6)
    assert FM_BAND.freq(1) == 87.6e6


def test_custom_ranges() -> None:
    band = custom_band(144e6, 148e6, "nbfm", 15e3)
    assert (band.count, band.freq(1)) == (267, 144.015e6)
    assert custom_band(118e6, 137e6, "am").spacing == STEP
    assert len(ScanPlan(custom_band(400e6, 460e6, "nbfm")).slices) < 35
    for start, stop, message in (
        (100e6, 100e6, "upwards"),
        (20e6, 30e6, "24 to 1766"),
        (1750e6, 1767e6, "24 to 1766"),
        (100e6, 161e6, "60 MHz"),
    ):
        with pytest.raises(ValueError, match=message):
            custom_band(start, stop, "am")
    with pytest.raises(ValueError, match="spacing"):
        custom_band(144e6, 148e6, "nbfm", 1.0)
    for start, stop in ((24e6, 24.2e6), (1765.9e6, 1766e6), (1706e6, 1766e6)):
        for s in ScanPlan(custom_band(start, stop, "nbfm")).slices:
            assert 24e6 <= s.center <= 1766e6


# -- finding signals (no threads, no engine) -----------------------------------------------------
class Quiet:
    def on_scan(self, state: dict[str, Any]) -> None:
        json.dumps(state)


class Bench:
    """Scans a source as the engine does, as fast as it goes."""

    def __init__(
        self,
        band: ScanBand,
        emitters: Sequence[Emitter] = (),
        threshold_db: float = 10,
        source: SyntheticSource | None = None,
        **options: Any,
    ) -> None:
        self.clock = Clock()
        self.service = ScanService(Quiet(), self.clock, self.clock)
        self.service.set_threshold(threshold_db)
        self.plan = self.service.begin(ScanPlan(band), "simulated")
        self.service.set_status("scanning")
        self.sweep = Sweep(self.plan)
        settings = {"noise_dbfs": -42, "emulate_rtlsdr": True} | options
        self.source = source or SyntheticSource(SCAN_RATE, emitters=emitters, **settings)
        self.index = 0

    def run(self, sweeps: int = 1, lose: Callable[[int], bool] = lambda i: False) -> Bench:
        looks = sweeps * len(self.plan.slices)
        done = 0
        for i in range(100 * looks):
            center = self.sweep.center
            if self.source.center_freq != center:
                self.source.tune(center)
            iq = self.source.generate(BLOCK)
            block = IqBlock(iq, self.index, center, SCAN_RATE, 1)
            self.index += BLOCK
            self.clock.now += BLOCK / SCAN_RATE
            if lose(i):
                continue
            look = self.sweep.take(block)
            if look is not None:
                self.service._collect(look)
                done += look.part == look.parts - 1
            if done == looks:
                return self
        raise AssertionError("the sweep doesn't end")

    @property
    def channels(self) -> dict[float, dict[str, Any]]:
        return {c["freq"]: c for c in self.service.state()["channels"]}

    @property
    def counts(self) -> dict[float, tuple[int, int]]:
        return {f: (c["heard"], c["looks"]) for f, c in self.channels.items()}


@pytest.mark.parametrize("band", BANDS.values(), ids=lambda b: b.id)
def test_noise_is_not_a_signal(band: ScanBand) -> None:
    """Nor is the DC spike, which the source has. Even at the highest sensitivity."""
    sweeps = max(2, 40 // len(ScanPlan(band).slices))
    bench = Bench(band, threshold_db=6, seed=5).run(sweeps)
    assert bench.counts == {}
    assert bench.service.state()["looks"] == sweeps


def test_neighboring_channels_are_told_apart() -> None:
    f = [AIRBAND.freq(k) for k in (744, 745, 747, 1200)]
    bench = Bench(
        AIRBAND,
        [
            AmTone(f[0], 700, 0.6, -30),
            AmTone(f[1], 2500, 0.6, -36),
            AmTone(f[2], 1000, 0.6, -45),
            AmTone(f[3], 3000, 0.9, -25),  # alone, with strong sidebands
        ],
    ).run(2)
    assert bench.counts == dict.fromkeys(f, (2, 2))
    levels = [bench.channels[x]["level_db"] for x in f]
    assert levels == pytest.approx([-30, -36, -45, -25], abs=1.6)


@pytest.mark.parametrize("off", [0, 2.5e3, -2.5e3])
def test_one_fm_transmission_is_one_channel(off: float) -> None:
    band = BANDS["2m"]
    f = band.freq(100)
    voices = [([300.0, 900.0, 2300.0], 5e3), ([1000.0], 3e3), ([3000.0], 2.5e3)]
    for tones, deviation in voices:
        bench = Bench(band, [FmTone(f + off, tones, deviation, -30)]).run(2)
        assert bench.counts == {f: (2, 2)}


def test_neighboring_fm_channels() -> None:
    band = BANDS["2m"]
    f, g = band.freq(100), band.freq(101)
    both = [FmTone(f, [400.0, 1100.0], 4e3, -30), FmTone(g, [600.0, 1500.0], 4e3, -35)]
    assert set(Bench(band, both).run().counts) == {f, g}


def test_a_broadcast_is_one_row() -> None:
    stations = [
        FmTone(88.5e6, [440.0, 554.4, 659.3], power_dbfs=-30),
        FmTone(97.3e6, [50.0, 3000.0, 19000.0], power_dbfs=-20),
        FmTone(97.6e6, [100.0, 700.0, 15000.0], power_dbfs=-26),
    ]
    bench = Bench(FM_BAND, stations).run(2)
    assert bench.counts == dict.fromkeys((88.5e6, 97.3e6, 97.6e6), (2, 2))


def test_something_much_wider_than_a_channel_is_listed_once() -> None:
    class Wide(SyntheticSource):
        """Noise from 145.2 to 145.5 MHz, like a digital signal."""

        def generate(self, n: int) -> ComplexArray:
            x = super().generate(n)
            rng = np.random.default_rng(self._n)
            spectrum = np.zeros(n, np.complex128)
            f = np.fft.fftfreq(n, 1 / SCAN_RATE) + self.center_freq
            inside = (f > 145.2e6) & (f < 145.5e6)
            spectrum[inside] = rng.standard_normal(2 * inside.sum()).view(np.complex128)
            return (x + np.fft.ifft(spectrum) * 20).astype(np.complex64)

    bench = Bench(BANDS["2m"], source=Wide(SCAN_RATE, noise_dbfs=-50)).run()
    assert len(bench.counts) == 1
    assert next(iter(bench.counts)) == pytest.approx(145.35e6, abs=100e3)


@pytest.mark.parametrize("name", ["airband", "fm"])
def test_signals_where_slices_meet_count_once(name: str) -> None:
    band = BANDS[name]
    slices = ScanPlan(band).slices
    last = band.freq(slices[2].end - 1)
    first = band.freq(slices[4].first)
    emitters: list[Emitter]
    if name == "fm":
        emitters = [FmTone(f, [300.0, 2000.0, 9000.0], 75e3, -25) for f in (last, first)]
    else:
        emitters = [AmTone(f, 1500, 0.6, -25) for f in (last, first)]
    assert Bench(band, emitters).run(3).counts == {last: (3, 3), first: (3, 3)}


def test_the_dc_spike_hides_no_channel() -> None:
    """The channels on both sides of it, with a much stronger spike than usual."""
    s = ScanPlan(AIRBAND).slices[3]
    near = [
        AIRBAND.freq(k) for k in (AIRBAND.nearest(s.center - 10), AIRBAND.nearest(s.center + 10))
    ]
    assert near[1] - near[0] == pytest.approx(STEP, abs=1)
    emitters = [AmTone(f, 600, 0.6, -40) for f in near]
    assert set(Bench(AIRBAND, emitters, dc_offset=0.1 + 0.05j).run().counts) == set(near)
    assert Bench(AIRBAND, dc_offset=0.1 + 0.05j).run().counts == {}


class Lagging(SyntheticSource):
    """Goes on delivering the old frequency for a while after a retune, labelled as the new one."""

    def __init__(self, emitters: Sequence[Emitter], lag: int) -> None:
        super().__init__(SCAN_RATE, emitters=emitters, noise_dbfs=-42)
        self.lag, self.left, self.old = lag, 0, 0.0

    def tune(self, freq_hz: float) -> None:
        self.old, self.left = self.center_freq, self.lag
        super().tune(freq_hz)

    def generate(self, n: int) -> ComplexArray:
        late = min(n, self.left)
        self.left -= late
        new = self._center_freq
        self._center_freq = self.old
        a = super().generate(late)
        self._center_freq = new
        return np.concatenate([a, super().generate(n - late)])


def test_samples_from_before_a_retune_are_discarded() -> None:
    """Twenty milliseconds of them: more than was measured, plus a block filled halfway."""
    f = AIRBAND.freq(100)
    source = Lagging([AmTone(f, 600, 0.6, -20)], round(0.020 * SCAN_RATE))
    assert Bench(AIRBAND, source=source).run(2).counts == {f: (2, 2)}
    too_late = Lagging([AmTone(f, 600, 0.6, -20)], round(0.060 * SCAN_RATE))
    assert len(Bench(AIRBAND, source=too_late).run(2).counts) > 1  # so this test can fail


def test_blocks_still_in_the_queue_are_not_used() -> None:
    sweep = Sweep(ScanPlan(AIRBAND))
    old, new = (s.center for s in sweep.plan.slices[:2])
    iq = np.zeros(BLOCK, np.complex64)

    def offer(center: float, index: int) -> bool:
        return sweep.take(IqBlock(iq, index * BLOCK, center, SCAN_RATE, 1)) is not None

    taken = [offer(old, i) for i in range(6)]
    assert taken == [False, False, True, True, True, True]
    assert sweep.center == new
    assert not any(offer(old, i) for i in range(6, 20))
    assert [offer(new, i) for i in range(20, 24)] == [False, False, True, True]


# -- counting ------------------------------------------------------------------------------------
def test_heard_in_so_many_looks() -> None:
    station = AmTone(119.1e6, 600, 0.6, -30)
    bench = Bench(AIRBAND)
    t = bench.clock.now
    for on in (0, 0, 1, 0, 1, 1, 0, 0):
        bench.source.emitters = [station] if on else []
        bench.run()
    c = bench.channels[119.1e6]
    assert (c["heard"], c["looks"], c["active"], c["always_on"]) == (3, 8, False, False)
    assert c["level_db"] < -60 < c["max_db"]
    sweep_s = 60 * BLOCK / SCAN_RATE
    assert c["first_heard"] == pytest.approx(t + 2 * sweep_s, abs=0.15)
    assert c["last_heard"] == pytest.approx(t + 5 * sweep_s, abs=0.15)
    state = bench.service.state()
    assert state["revisit_s"] == pytest.approx(sweep_s, abs=0.01)
    assert (state["looks"], state["look_s"], state["continuous"]) == (8, 0.054, False)
    bench.source.emitters = [station]
    assert bench.run().channels[119.1e6]["active"]


def test_a_narrow_band_is_watched_all_the_time() -> None:
    bench = Bench(PMR, [FmTone(PMR.freq(3), 900, 2e3, -40)]).run(30)
    assert bench.source.center_freq > 446.2e6  # the spike is outside
    c = bench.channels[PMR.freq(3)]
    assert (c["heard"], c["looks"], c["always_on"]) == (30, 30, True)
    state = bench.service.state()
    assert state["continuous"]
    assert state["revisit_s"] == pytest.approx(state["look_s"], abs=0.002)  # no gaps


def test_always_on_needs_enough_looks() -> None:
    bench = Bench(PMR, [Tone(PMR.freq(3), -40)]).run(19)
    assert not bench.channels[PMR.freq(3)]["always_on"]
    assert bench.run(1).channels[PMR.freq(3)]["always_on"]
    bench.source.emitters = []
    assert bench.run(1).channels[PMR.freq(3)]["always_on"]  # nearly every look
    assert not bench.run(3).channels[PMR.freq(3)]["always_on"]


def test_an_incomplete_look_is_repeated_or_not_counted() -> None:
    station = [Tone(AIRBAND.freq(5), -30)]
    lost = Bench(AIRBAND, station).run(3, lose=lambda i: i % 7 == 3)
    assert lost.counts == {AIRBAND.freq(5): (3, 3)}
    # Skipped in the queue to the analysis: that look is missing, and nothing else.
    bench = Bench(AIRBAND, station)
    collect = bench.service._collect
    seen = 0

    def skip(block: IqBlock) -> None:
        nonlocal seen
        seen += 1
        if seen != 2:
            collect(block)

    bench.service._collect = skip  # type: ignore[method-assign]
    assert bench.run(2).counts == {AIRBAND.freq(5): (1, 1)}


def test_sensitivity() -> None:
    weak = [Tone(AIRBAND.freq(500), -62)]
    assert Bench(AIRBAND, weak, threshold_db=20).run().counts == {}
    assert Bench(AIRBAND, weak, threshold_db=10).run().counts


def test_memory_is_limited() -> None:
    bench = Bench(AIRBAND)
    r = bench.service._results
    assert r is not None
    part = _flat_slice(AIRBAND)
    for i in range(300):  # each is heard once, the first one twice
        bench.clock.now += 1
        bench.service._count(r, 0, part, {i % 228: -30.0} if i < 228 else {i: -30.0})
        if i == 0:
            bench.service._count(r, 0, part, {0: -30.0})
    state = bench.service.state()
    assert len(state["channels"]) == 200
    assert state["dropped"]
    assert AIRBAND.freq(0) in bench.channels  # heard more often than the others
    assert AIRBAND.freq(1) not in bench.channels
    # All active at once: the rest is left out, and those kept keep their counts.
    bench.service.clear()
    r = bench.service._results
    assert r is not None
    bench.service._count(r, 0, part, {k: -30.0 - k / 100 for k in range(228)})
    assert len(r.channels) == 200
    assert 0 in r.channels and 227 not in r.channels
    assert len(state["spectrum"]["level"]) <= 800
    assert len(json.dumps(state)) < 60_000


def _flat_slice(band: ScanBand) -> Any:
    from radiokit.analysis.scanner import ScanSlice

    f = np.arange(band.start, band.start + 3e6, 586.0)
    return ScanSlice(f, np.full(f.size, -75.0), np.full(f.size, -75.0))


def test_results_continue_with_the_same_band_only() -> None:
    bench = Bench(PMR, [Tone(PMR.freq(3), -40)]).run(5)
    service = bench.service
    service.set_status("stopped")
    state = service.state()
    assert not state["channels"][0]["active"]
    assert service.begin(ScanPlan(PMR), "simulated") is bench.plan
    bench.clock.now += 1000  # this says nothing about how often it is looked at
    service.set_status("scanning")
    assert bench.run(5).counts == {PMR.freq(3): (10, 10)}
    assert service.state()["revisit_s"] < 1
    service.clear()
    assert (service.state()["channels"], service.state()["looks"]) == ([], 0)
    assert bench.run(2).counts == {PMR.freq(3): (2, 2)}
    assert service.begin(ScanPlan(PMR), "rtlsdr") is not bench.plan  # another radio
    assert service.state()["channels"] == []
    service.begin(ScanPlan(AIRBAND), "rtlsdr")
    assert service.state()["band"]["id"] == "airband"


def test_a_late_look_at_the_old_band_is_ignored() -> None:
    bench = Bench(PMR, [Tone(PMR.freq(3), -40)])
    bench.service.begin(ScanPlan(AIRBAND), "simulated")
    assert bench.run(2).counts == {}


def test_at_most_two_messages_a_second() -> None:
    times: list[float] = []

    class Out:
        def on_scan(self, state: dict[str, Any]) -> None:
            times.append(time.monotonic())

    service = ScanService(Out())
    service.launch()
    end = time.monotonic() + 2.2
    i = 0
    while time.monotonic() < end:
        i += 1
        service.set_threshold(10 + i % 7)
        time.sleep(0.01)
    n = len(times)
    assert 4 <= n <= 5
    assert np.diff(times).min() >= 0.49
    time.sleep(1.2)
    assert len(times) <= n + 1  # nothing new, nothing sent
    service.close()


def test_a_slow_analysis_does_not_hold_up_the_engine() -> None:
    service = ScanService(Quiet())
    service.launch()
    hold = threading.Event()
    service._worker.call(lambda: hold.wait(10) and None)
    plan = service.begin(ScanPlan(PMR), "simulated")
    sweep = Sweep(plan)
    iq = np.zeros(BLOCK, np.complex64)
    t0 = time.perf_counter()
    for i in range(2000):
        look = sweep.take(IqBlock(iq, i * BLOCK, sweep.center, SCAN_RATE, 1))
        if look is not None:
            service.offer(look)
    assert time.perf_counter() - t0 < 1
    assert len(service._worker._queue) <= 65
    hold.set()
    service.close()


def test_the_command_line_scan_is_unchanged() -> None:
    """`scan` shares its parts with the browser interface; this is what it did before."""
    make = lambda: SyntheticSource(2.4e6, 88e6, default_scene(), -42, emulate_rtlsdr=True)  # noqa: E731
    result = scan(make(), 88e6, 95e6, 2e6, averages=16)
    source, f, p, n = make(), [], [], []
    for center in (89e6, 91e6, 93e6, 95e6):
        source.tune(center)
        spec = psd(source.capture(16 * 1024), 2.4e6, nfft=1024, overlap=0.0)
        db = suppress_dc(spec.power_db, 2)
        keep = (spec.offsets >= -1e6) & (spec.offsets < 1e6)
        f.append(center + spec.offsets[keep])
        p.append(db[keep])
        n.append(np.full(int(keep.sum()), np.median(db[keep])))
    freqs, power, floor = np.concatenate(f), np.concatenate(p), np.concatenate(n)
    inside = (freqs >= 88e6) & (freqs <= 95e6)
    assert np.array_equal(result.freqs, freqs[inside])
    assert np.array_equal(result.power_db, power[inside])
    assert np.array_equal(result.noise_floor_db, floor[inside])
    assert result.signals == detect_signals(
        freqs[inside], power[inside], noise_floor_db=floor[inside], merge_gap_hz=25e3
    )
    assert result.signals


# -- the radio -----------------------------------------------------------------------------------
class ScanRecorder(AircraftRecorder):
    """Also remembers what the scanner says."""

    def __init__(self) -> None:
        super().__init__()
        self.scans: list[dict[str, Any]] = []

    def on_scan(self, state: dict[str, Any]) -> None:
        json.dumps(state)
        self.scans.append(state)


class Radio:
    """An engine with a scanner and a tracker."""

    def __init__(
        self,
        out: ScanRecorder,
        folder: Path,
        factory: Callable[[SourceConfig], SampleSource] = build_source,
        config: SourceConfig = FM,
    ) -> None:
        self.out = out
        self.library = RecordingLibrary(folder / "recordings", min_free_bytes=0)
        self.scanner = ScanService(out)
        self.engine = Engine(
            out,
            factory,
            config,
            STATION,
            self.library,
            aircraft=AircraftService(out),
            scanner=self.scanner,
        )
        self.engine.launch()

    def scan(self, band: ScanBand = AIRBAND, threshold_db: float = 10) -> None:
        self.engine.start_scanning(band, threshold_db).result(5)

    def stop(self) -> None:
        self.engine.stop_scanning().result(5)

    @property
    def state(self) -> dict[str, Any]:
        return self.out.states[-1]

    @property
    def tuned(self) -> tuple[Any, ...]:
        """Running, scanning, hardware frequency, sample rate, gain, receiver."""
        s = self.state
        source, receiver = s["source"], s["receiver"]
        return (
            s["running"],
            s["scanning"],
            source["center_freq"],
            source["sample_rate"],
            source["gain"],
            receiver["freq"],
            receiver["mode"],
            receiver["squelch_db"],
        )

    @property
    def status(self) -> str:
        return str(self.scanner.state()["status"])

    @property
    def looks(self) -> int:
        return int(self.scanner.state()["looks"])


SETTINGS = (100.35e6, 2.048e6, 30, 100.1e6, "wbfm", -70)
BEFORE = (True, False, *SETTINGS)


@pytest.fixture
def out() -> ScanRecorder:
    return ScanRecorder()


@pytest.fixture
def radio(out: ScanRecorder, tmp_path: Path) -> Iterator[Radio]:
    r = Radio(out, tmp_path)
    yield r
    r.engine.close()


def heard(out: ScanRecorder) -> bool:
    return bool(np.frombuffer(out.audio[-1][1], np.float32, offset=16).any())


def test_scanning_and_back(radio: Radio, out: ScanRecorder) -> None:
    radio.engine.start(FM).result(5)
    wait_for(lambda: bool(out.rows) and bool(out.audio) and heard(out))
    radio.scan()
    # What the page shows is what the radio goes back to.
    assert radio.tuned == (True, True, *SETTINGS)
    assert radio.status == "scanning"
    wait_for(lambda: radio.looks >= 1)
    out.states.clear()
    out.rows.clear()
    out.audio.clear()
    n = radio.looks
    wait_for(lambda: radio.looks >= n + 2)
    assert out.states == []  # hopping isn't tuning
    assert out.rows == []  # nor does it reach the waterfall
    assert sum(s for s, _ in out.audio) > 1  # listeners get silence, and no gap
    assert not any(np.frombuffer(f, np.float32, offset=16).any() for _, f in out.audio)
    assert out.meters[-1]["level_db"] is None
    assert 121.5e6 in {c["freq"] for c in radio.scanner.state()["channels"]}
    radio.stop()
    assert radio.tuned == BEFORE
    assert radio.status == "stopped"
    wait_for(lambda: bool(out.rows) and heard(out))
    assert all(decode(f)[0]["center"] == 100.35e6 for _, f in out.rows)
    assert radio.scanner.state()["channels"]  # they stay
    radio.stop()
    assert radio.tuned == BEFORE


def test_an_airband_sweep_takes_less_than_two_seconds(radio: Radio) -> None:
    radio.scan()
    wait_for(lambda: radio.scanner.state()["revisit_s"] is not None)
    assert radio.scanner.state()["revisit_s"] < 2


def test_a_stopped_radio_stops_again(radio: Radio) -> None:
    radio.scan()
    assert radio.tuned == (True, True, *SETTINGS)
    radio.stop()
    assert radio.tuned == (False, False, *SETTINGS)


def test_the_sensitivity_changes_without_a_restart(radio: Radio, out: ScanRecorder) -> None:
    radio.scan()
    n = len(out.states)
    radio.scan(threshold_db=25)
    assert len(out.states) == n
    assert radio.scanner.state()["threshold_db"] == 25
    radio.scan(FM_BAND)  # another band is a new list, and the way back stays
    assert radio.scanner.state()["band"]["id"] == "fm"
    radio.stop()
    assert radio.tuned == (False, False, *SETTINGS)


def test_using_the_radio_ends_scanning(radio: Radio) -> None:
    airband = SourceConfig(kind="simulated", center_freq=121.7e6, sample_rate=1.024e6)
    am = ReceiverSettings(freq=121.5e6, mode="am")
    adsb = SourceConfig(kind="simulated", center_freq=1090e6, sample_rate=2e6)
    other = STATION.model_copy(update={"freq": 99.5e6})
    uses: list[tuple[Callable[[], Any], float, float]] = [
        (lambda: radio.engine.start(airband, am), 121.7e6, 121.5e6),
        (lambda: radio.engine.start(adsb, am.model_copy(update={"freq": 1090e6})), 1090e6, 1090e6),
        (lambda: radio.engine.set_center(100.2e6), 100.2e6, 100.1e6),
        (lambda: radio.engine.set_receiver(other), 100.35e6, 99.5e6),
        (lambda: radio.engine.listen_to(am), 121.75e6, 121.5e6),
    ]
    for use, center, freq in uses:
        radio.engine.start(FM, STATION).result(5)
        radio.scan(PMR)
        use().result(5)
        assert radio.status == "stopped"
        assert (radio.tuned[:3], radio.tuned[5]) == ((True, False, center), freq)
        now = radio.tuned
        radio.stop()  # nothing to stop
        assert radio.tuned == now
    radio.scan(PMR)
    radio.engine.stop().result(5)
    assert not radio.state["running"]
    assert radio.status == "stopped"


def test_gain_and_correction(out: ScanRecorder, tmp_path: Path) -> None:
    """They can be changed meanwhile. The gain is for scanning; the correction is the dongle's."""
    config = FM.model_copy(update={"kind": "rtlsdr", "gain": "auto"})
    fakes: list[FakeRtlSdr] = []

    def dongle(c: SourceConfig) -> SampleSource:
        fakes.append(fake := FakeRtlSdr(callback_interval_s=0.005))
        return RtlSdrSource(c.center_freq, c.sample_rate, c.gain, c.ppm, sdr_factory=lambda: fake)

    radio = Radio(out, tmp_path, dongle, config)
    try:
        radio.engine.start(config).result(5)
        radio.scan()
        plan = ScanPlan(AIRBAND)
        first = next(v for name, v in fakes[-1].calls if name == "center_freq")
        assert first == plan.slices[0].center
        assert dict(fakes[-1].calls)["gain"] == 29.7  # automatic gain wouldn't settle
        wait_for(lambda: len([1 for name, _ in fakes[-1].calls if name == "center_freq"]) > 11)
        tuned = [v for name, v in fakes[-1].calls if name == "center_freq"]
        assert tuned[:11] == [s.center for s in plan.slices] + [first]
        radio.engine.set_gain(20.7).result(5)
        radio.engine.set_ppm(7).result(5)
        assert radio.status == "scanning"
        assert radio.state["tuner"]["gain_db"] == 20.7
        assert radio.state["source"]["ppm"] == 7
        radio.stop()
        assert radio.tuned == (True, False, 100.35e6, 2.048e6, "auto", 100.1e6, "wbfm", -70)
        assert dict(fakes[-1].calls)["ppm"] == 7
        # A gain chosen by the user is kept.
        radio.engine.set_gain(36.4).result(5)
        radio.scan(PMR)
        assert dict(fakes[-1].calls)["gain"] == 36.4
        radio.stop()
        assert not any(name == "bias_tee" and on for f in fakes for name, on in f.calls)
    finally:
        radio.engine.close()


def test_direct_sampling_is_switched_off_and_on_again(radio: Radio) -> None:
    hf = SourceConfig(kind="simulated", center_freq=7.3e6, sample_rate=2.048e6, direct_sampling=2)
    radio.engine.start(hf, ReceiverSettings(freq=7.1e6, mode="lsb")).result(5)
    radio.scan(PMR)
    assert radio.engine._config.direct_sampling == 0
    radio.stop()
    assert radio.state["source"]["direct_sampling"] == 2
    radio.engine.listen_to(ReceiverSettings(freq=121.5e6, mode="am")).result(5)
    assert radio.state["source"]["direct_sampling"] == 0


def test_listening_to_a_channel(radio: Radio, out: ScanRecorder) -> None:
    """While scanning, after it, and with the radio off; clear of the DC spike each time."""
    channel = ReceiverSettings(freq=121.5e6, mode="am", bandwidth_hz=8e3)
    expected = (121.75e6, 2.048e6, 30, 121.5e6, "am", None)
    radio.engine.start(FM).result(5)
    radio.scan()
    radio.engine.listen_to(channel).result(5)
    assert radio.tuned == (True, False, *expected)
    out.audio.clear()
    wait_for(lambda: bool(out.audio) and heard(out))
    on_the_spike = ReceiverSettings(freq=121.75e6, mode="am", bandwidth_hz=8e3)
    radio.engine.listen_to(on_the_spike).result(5)
    assert radio.tuned[2] == 122e6
    radio.engine.stop().result(5)
    radio.engine.listen_to(channel).result(5)
    assert radio.tuned[0] and radio.tuned[5] == 121.5e6
    # Resuming, and stopping, leads back to that channel.
    now = radio.tuned
    radio.scan()
    radio.stop()
    assert radio.tuned == now


def record(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    source = SyntheticSource(1.024e6, 100e6, [Tone(100.1e6)], emulate_rtlsdr=True)
    with SigMFRecorder.from_source_info(folder / "old", source.info()) as rec:
        rec.write(source.generate(500_000))


def test_not_during_a_recording(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    for iq in (True, False):
        radio.engine.start_recording(iq=iq, audio=not iq).result(5)
        with pytest.raises(EngineError, match=r"A recording is running\. Stop it first: scanning"):
            radio.scan()
        assert radio.tuned == BEFORE
        radio.engine.stop_recording().result(5)
    radio.scan()
    with pytest.raises(EngineError, match="Stop scanning to record"):
        radio.engine.start_recording(iq=True, audio=True).result(5)
    assert radio.status == "scanning"
    radio.stop()
    radio.engine.start_recording(iq=True, audio=False).result(5)
    with pytest.raises(EngineError, match="locked"):
        radio.engine.listen_to(ReceiverSettings(freq=121.5e6, mode="am")).result(5)


def test_not_while_a_recording_is_played(radio: Radio) -> None:
    record(radio.library.folder)
    play = SourceConfig(kind="recording", recording=radio.library.list()[0]["id"])
    radio.engine.start(FM).result(5)
    radio.scan(PMR)
    radio.engine.start(play).result(5)  # using the radio for something else
    assert radio.status == "stopped"
    with pytest.raises(EngineError, match=r"being played\. Go back"):
        radio.scan()
    live = SourceConfig(**radio.state["live"])
    assert live.center_freq == 100.35e6
    # When it has been closed, the live radio is used, and the way back leads to the recording.
    radio.engine.stop().result(5)
    radio.scan(PMR)
    assert radio.scanner.state()["source"] == "simulated"
    radio.stop()
    assert radio.state["source"]["kind"] == "recording"
    radio.engine.listen_to(ReceiverSettings(freq=121.5e6, mode="am")).result(5)
    assert (radio.state["source"]["kind"], radio.state["running"]) == ("simulated", True)


def test_a_pass_interrupts_scanning(radio: Radio, out: ScanRecorder) -> None:
    radio.engine.start(FM).result(5)
    radio.scan()
    wait_for(lambda: radio.looks >= 1)
    radio.engine.begin_pass(PassTarget(145.8e6)).result(5)
    assert radio.state["recording"]["iq"]
    assert not radio.state["scanning"]
    assert radio.status == "paused"
    n = radio.looks
    out.rows.clear()
    wait_for(lambda: len(out.rows) > 5)  # the pass can be watched
    assert radio.looks <= n + 1
    radio.scan(threshold_db=15)  # only the sensitivity
    with pytest.raises(EngineError, match="Start scanning when it is over"):
        radio.scan(FM_BAND)
    n = radio.looks
    radio.engine.end_pass().result(5)
    assert radio.tuned == (True, True, *SETTINGS)
    assert radio.status == "scanning"
    wait_for(lambda: radio.looks > n)  # the same list
    radio.stop()
    assert radio.tuned == BEFORE


def test_stopping_and_interfering_during_a_pass(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.scan()
    radio.engine.begin_pass(PassTarget(145.8e6)).result(5)
    radio.stop()
    assert radio.state["recording"]["iq"]
    assert radio.status == "stopped"
    radio.engine.end_pass().result(5)
    assert radio.tuned == BEFORE
    radio.scan()
    radio.engine.begin_pass(PassTarget(145.8e6)).result(5)
    radio.engine.stop_recording().result(5)
    radio.engine.start(FM, STATION).result(5)
    assert radio.status == "stopped"
    radio.engine.end_pass().result(5)
    assert radio.tuned == BEFORE


def test_switching_between_scanning_and_tracking(radio: Radio, out: ScanRecorder) -> None:
    radio.engine.start(FM).result(5)
    radio.scan()
    radio.engine.start_tracking().result(5)
    assert radio.status == "stopped"
    assert radio.tuned[:3] == (True, False, 1090e6)
    wait_for(lambda: out.status == "live")
    radio.stop()  # not what is running
    assert radio.tuned[2] == 1090e6
    radio.scan(FM_BAND)
    assert radio.tuned == (True, True, *SETTINGS)
    assert radio.engine._config.gain == 30  # the user's, not that for aircraft
    wait_for(lambda: out.status == "stopped")
    radio.engine.stop_tracking().result(5)
    assert radio.status == "scanning"
    radio.engine.start_tracking().result(5)
    radio.engine.stop_tracking().result(5)
    assert radio.tuned == BEFORE
    radio.engine.start_tracking().result(5)
    radio.scan()
    radio.stop()
    assert radio.tuned == BEFORE


class Picky(SyntheticSource):
    """Refuses to tune above 130 MHz, and can be unplugged."""

    unplugged = False

    def tune(self, freq_hz: float) -> None:
        if freq_hz > 130e6:
            raise OSError("PLL not locked")
        super().tune(freq_hz)

    def generate(self, n: int) -> ComplexArray:
        if Picky.unplugged:
            raise OSError(-4, "LIBUSB_ERROR_NO_DEVICE")
        return super().generate(n)

    def open(self) -> None:
        if Picky.unplugged:
            raise RuntimeError("no RTL-SDR found")
        super().open()


@pytest.fixture
def picky(out: ScanRecorder, tmp_path: Path) -> Iterator[Radio]:
    Picky.unplugged = False
    r = Radio(out, tmp_path, lambda c: Picky(c.sample_rate, c.center_freq, realtime=True))
    r.engine.start(FM).result(5)
    yield r
    r.engine.close()


def test_a_refused_frequency_ends_scanning(picky: Radio, out: ScanRecorder) -> None:
    picky.scan()
    wait_for(lambda: picky.status == "stopped")
    wait_for(lambda: picky.tuned == BEFORE)
    assert "refused 130." in picky.scanner.state()["problem"]
    assert picky.state["error"] is None
    out.rows.clear()
    wait_for(lambda: len(out.rows) > 3)
    picky.scan(PMR)  # tuned to when it is opened
    assert picky.scanner.state()["problem"] is None


def test_unplugging_while_scanning(picky: Radio) -> None:
    picky.scan()
    Picky.unplugged = True
    wait_for(lambda: picky.state["error"] is not None)
    assert picky.state["error"]["code"] in ("device_lost", "no_device")
    assert picky.tuned == (False, False, *SETTINGS)
    assert picky.status == "stopped"
    with pytest.raises(EngineError) as error:
        picky.scan()
    assert error.value.code == "no_device"
    assert picky.tuned == (False, False, *SETTINGS)
    Picky.unplugged = False
    picky.scan(PMR)
    assert picky.state["error"] is None
    assert picky.status == "scanning"


def test_an_engine_without_a_scanner(tmp_path: Path) -> None:
    engine = Engine(AircraftRecorder(), config=FM, library=RecordingLibrary(tmp_path))
    engine.launch()
    with pytest.raises(EngineError, match="not available"):
        engine.start_scanning(AIRBAND, 10).result(5)
    engine.close()


# -- simulation ----------------------------------------------------------------------------------
def test_simulated_stations_keep_their_schedule() -> None:
    station = Intermittent(Tone(119.1e6, -20), on_s=2, period_s=5, start_s=1)
    t = np.array([0.5, 1.0, 2.9, 3.1, 5.9, 6.1, 7.9, 8.1])
    assert station.is_on(t).tolist() == [False, True, True, False, False, True, True, False]
    # The same however it is cut into blocks, also where all of a block is silent.
    a = SyntheticSource(1e4, 119.1e6, [station], noise_dbfs=None)
    b = SyntheticSource(1e4, 119.1e6, [station], noise_dbfs=None)
    whole = a.generate(80_000)
    assert np.array_equal(whole, np.concatenate([b.generate(1000) for _ in range(80)]))
    assert np.abs(whole).max() > 0 and np.abs(whole[:9000]).max() == 0


def test_the_simulated_airband() -> None:
    stations = [e for e in default_scene() if isinstance(e, Intermittent)]
    freqs = sorted(e.freq for e in stations)
    assert min(np.diff(freqs)) == pytest.approx(STEP)
    assert all(118e6 <= f < 137e6 and abs(f - 121.5e6) > 1.3e6 for f in freqs)


# -- over the network ----------------------------------------------------------------------------
def test_commands_are_checked() -> None:
    def scan_command(**fields: Any) -> Any:
        return parse_command(json.dumps({"cmd": "scan", "id": 1, **fields}))

    assert scan_command(on=True, band="airband").scan_band is AIRBAND
    custom = scan_command(on=True, band={"start": 144e6, "stop": 148e6, "mode": "nbfm"})
    assert isinstance(custom, Scan)
    assert custom.scan_band.count == 321
    for bad in (
        {"on": True},
        {"on": True, "band": "cellular"},
        {"on": True, "band": "airband", "threshold_db": 1},
        {"on": True, "band": {"start": 1e6, "stop": 2e6, "mode": "am"}},
        {"on": True, "band": {"start": 100e6, "stop": 200e6, "mode": "am"}},
        {"on": True, "band": {"start": 144e6, "stop": 148e6, "mode": "usb"}},
    ):
        with pytest.raises(ValueError):
            scan_command(**bad)
    settings = {"freq": 118008333, "mode": "am", "bandwidth_hz": 8000}
    assert isinstance(
        parse_command(json.dumps({"cmd": "listen", "id": 1, "settings": settings})), ListenTo
    )


def test_new_browsers_get_the_results() -> None:
    hub = Hub()
    hub.on_scan({"type": "scan", "channels": []})
    assert "scan" in hub._current


def test_from_a_browser(port: int) -> None:
    with ws(port) as conn:
        hello = until(conn, "hello")
        assert [b["id"] for b in hello["scan"]["bands"]] == list(BANDS)
        assert until(conn, "scan")["status"] == "stopped"
        reply = request(conn, cmd="scan", on=True, band={"start": 1, "stop": 2, "mode": "am"})
        assert "24 to 1766 MHz" in reply["error"]["message"]
        assert request(conn, cmd="scan", on=True, band="airband")["ok"]
        for _ in range(12):
            state = until(conn, "scan")
            if state["channels"]:
                break
        assert state["status"] == "scanning"
        assert request(conn, cmd="scan_clear")["ok"]
        settings = {"freq": 121.5e6, "mode": "am", "bandwidth_hz": 8e3}
        assert request(conn, cmd="listen", settings=settings)["ok"]
        assert not request(conn, cmd="scan")["ok"]
        assert request(conn, cmd="scan", on=False)["ok"]
