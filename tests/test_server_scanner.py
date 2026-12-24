"""The scanner in the browser interface: bands, looks, counting, and restoring the radio."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

pytest.importorskip("fastapi", reason="needs the 'ui' extra")

from pydantic import ValidationError

from fake_rtlsdr import FakeRtlSdr
from radiokit.dsp.types import ComplexArray
from radiokit.server.aircraft import AircraftService
from radiokit.server.bands import (
    BANDS,
    SCAN_RATE,
    Band,
    ScanSettings,
    make_band,
    make_plan,
)
from radiokit.server.config import SourceConfig, build_source
from radiokit.server.engine import Engine, EngineError
from radiokit.server.receiver import ReceiverSettings
from radiokit.server.recordings import RecordingLibrary
from radiokit.server.scanner import SETTLE_S, Hopper, ScanResults, ScanService
from radiokit.server.workers import IqBlock, Look
from radiokit.sinks import SigMFRecorder
from radiokit.sources import AmTone, Emitter, FmTone, RtlSdrSource, SyntheticSource, Tone
from radiokit.sources.base import SampleSource
from radiokit.sources.synthetic import Intermittent, default_scene
from test_server_aircraft import AircraftRecorder
from test_server_engine import wait_for
from test_server_web import port, request, static, until, ws

__all__ = ["port", "static"]  # fixtures

FM = SourceConfig(kind="simulated", center_freq=100.35e6, sample_rate=2.048e6, gain=25)
STATION = ReceiverSettings(freq=100.1e6, mode="wbfm", squelch_db=-70)
AIRBAND = ScanSettings(band="airband")
PMR = ScanSettings(band="pmr446")
BLOCK = 32_768


def custom(start: float, stop: float, mode: str = "nbfm", **more: Any) -> ScanSettings:
    return ScanSettings(band="custom", start_hz=start, stop_hz=stop, mode=mode, **more)  # type: ignore[arg-type]


# -- bands ---------------------------------------------------------------------------------------
def test_channels_are_where_the_plans_put_them() -> None:
    air = BANDS["airband"]
    assert [round(air.carrier(k)) for k in range(4)] == [118e6, 118_008_333, 118_016_667, 118.025e6]
    assert round(air.carrier(air.channel(136.9917e6))) == 136_991_667
    assert BANDS["pmr446"].carrier(15) == 446.19375e6
    assert BANDS["marine"].carrier(BANDS["marine"].channel(161.975e6)) == 161.975e6
    for freq in (146.52e6, 145.2125e6, 146.985e6, 145.5e6):  # of different channel plans
        band = BANDS["2m"]
        assert band.carrier(band.channel(freq)) == freq
    for freq in (446.00625e6, 27.405e6, 433.92e6):
        band = make_band(custom(freq - 1e6, freq + 1e6))
        assert band.carrier(band.channel(freq)) == freq
    band = make_band(custom(120e6, 121e6, "am"))
    assert round(band.carrier(band.channel(120.108e6))) == 120_108_333


@pytest.mark.parametrize(
    "band",
    [
        *BANDS.values(),
        make_band(custom(24e6, 84e6)),
        make_band(custom(1700e6, 1766e6 - 7e6)),
        make_band(custom(1765.8e6, 1766e6)),
        make_band(custom(225e6, 226.5e6, "am")),
        make_band(custom(200e6, 230e6, "wbfm")),
    ],
    ids=lambda b: f"{b.id}-{b.start_hz / 1e6:g}",
)
def test_every_channel_belongs_to_one_slice_and_none_to_the_spike(band: Band) -> None:
    plan = make_plan(band)
    first = int(np.ceil((band.start_hz - band.first_hz) / band.raster_hz - 1e-6))
    last = int(np.floor((band.stop_hz - band.first_hz) / band.raster_hz + 1e-6))
    freqs = band.first_hz + np.arange(first, last + 1) * band.raster_hz
    owners = np.sum([(freqs >= s.lower_hz) & (freqs < s.upper_hz) for s in plan.slices], 0)
    assert np.all(owners == 1)
    assert plan.width_hz <= 0.9 * SCAN_RATE
    for s in plan.slices:
        assert 24e6 <= s.center_hz <= 1766e6
        # Everything the slice is responsible for is seen, with room for a whole signal.
        own = freqs[(freqs >= s.lower_hz) & (freqs < s.upper_hz)]
        assert np.abs(own - s.center_hz).max() + band.bandwidth_hz / 2 <= plan.width_hz / 2
        if band.mode != "wbfm" and band.raster_hz >= 5e3:
            assert np.abs(freqs - s.center_hz).min() > 2400  # clear of the DC spike


def test_narrow_bands_are_watched_without_hopping() -> None:
    assert make_plan(BANDS["pmr446"]).continuous
    assert make_plan(make_band(custom(145e6, 146.9e6))).continuous
    assert not make_plan(BANDS["2m"]).continuous
    assert len(make_plan(BANDS["airband"]).slices) == 10


@pytest.mark.parametrize(
    "bad",
    [
        {"band": "custom", "start_hz": 100e6, "stop_hz": 101e6},
        {"band": "custom"},
        {"band": "custom", "start_hz": 100e6, "stop_hz": 161e6, "mode": "am"},
        {"band": "custom", "start_hz": 23e6, "stop_hz": 25e6, "mode": "am"},
        {"band": "custom", "start_hz": 1760e6, "stop_hz": 1767e6, "mode": "am"},
        {"band": "custom", "start_hz": 101e6, "stop_hz": 100e6, "mode": "am"},
        {"band": "custom", "start_hz": 100e6, "stop_hz": 100.01e6, "mode": "am"},
        {"band": "custom", "start_hz": 100e6, "stop_hz": 101e6, "mode": "usb"},
        {"band": "airband", "start_hz": 100e6},
        {"band": "airband", "threshold_db": 2},
        {"band": "cellular"},
    ],
)
def test_impossible_settings(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ScanSettings(**bad)


# -- which samples are used ----------------------------------------------------------------------
def feed(hopper: Hopper, freq: float, index: int = 0) -> tuple[IqBlock | None, bool]:
    return hopper.take(IqBlock(np.zeros(BLOCK, np.complex64), index, freq, SCAN_RATE, 1))


def test_samples_from_before_a_retune_are_thrown_away() -> None:
    plan = make_plan(BANDS["2m"])
    hopper = Hopper(plan)
    for number in range(7):
        k = number % 3
        old = plan.slices[k - 1].center_hz
        assert feed(hopper, old) == (None, False)  # were waiting in the queue
        settling = 0
        while (got := feed(hopper, plan.slices[k].center_hz))[0] is None:
            assert not got[1]
            settling += BLOCK
        assert settling >= SETTLE_S * SCAN_RATE
        looks = [got[0].look if got[0] else None]
        while not got[1]:
            got = feed(hopper, plan.slices[k].center_hz)
            looks.append(got[0].look if got[0] else None)
        assert [x.first for x in looks if x] == [True, False, False, False]
        assert [x.last for x in looks if x] == [False, False, False, True]
        assert {(x.number, x.slice) for x in looks if x} == {(number, k)}
        assert hopper.target == plan.slices[(k + 1) % 3].center_hz


def test_a_single_slice_is_never_left() -> None:
    plan = make_plan(BANDS["pmr446"])
    hopper = Hopper(plan)
    got = [feed(hopper, plan.slices[0].center_hz) for _ in range(40)]
    assert not any(hop for _, hop in got)
    assert [b is None for b, _ in got] == [True, True, *[False] * 38]
    assert max(b.look.number for b, _ in got if b and b.look) == 4


# -- results -------------------------------------------------------------------------------------
class Bench:
    """Feeds looks at an invented band straight to a scanner, without an engine."""

    def __init__(self, settings: ScanSettings, emitters: list[Emitter], **source: Any) -> None:
        self.messages: list[dict[str, Any]] = []
        self.now = 100.0
        self.service = ScanService(self, clock=lambda: self.now)
        self.service.set_threshold(settings.threshold_db)
        self.service._worker.start()
        self.plan = make_plan(make_band(settings))
        self.service.begin(self.plan, "simulated")
        options = {"noise_dbfs": -42.0, "emulate_rtlsdr": True, **source}
        self.source = SyntheticSource(SCAN_RATE, 100e6, emitters, **options)
        self.number = 0
        self.index = 0

    def on_scan(self, state: dict[str, Any]) -> None:
        self.messages.append(state)

    def look(self, index: int, blocks: int = 4, skip: int | None = None) -> None:
        self.source.tune(self.plan.slices[index].center_hz)
        for k in range(blocks):
            block = IqBlock(
                self.source.generate(BLOCK),
                self.index,
                self.source.center_freq,
                SCAN_RATE,
                1,
                look=Look(self.number, index, k == 0, k == blocks - 1),
            )
            self.index += BLOCK
            if k != skip:
                self.service.offer(block)
        self.number += 1
        self.settle()

    def settle(self) -> None:
        done = threading.Event()
        self.service._worker.call(done.set)
        assert done.wait(10)

    def sweep(self, times: int = 1) -> list[dict[str, Any]]:
        for _ in range(times):
            for k in range(len(self.plan.slices)):
                self.look(k)
            self.now += 1
        return self.channels

    @property
    def channels(self) -> list[dict[str, Any]]:
        state = self.service.state()
        json.dumps(state, allow_nan=False)
        return list(state["channels"])


@pytest.fixture
def bench() -> Iterator[Callable[..., Bench]]:
    made: list[Bench] = []

    def make(settings: ScanSettings, emitters: list[Emitter] | None = None, **kw: Any) -> Bench:
        made.append(Bench(settings, emitters or [], **kw))
        return made[-1]

    yield make
    for b in made:
        b.service._worker.stop()


def freqs(channels: list[dict[str, Any]]) -> list[int]:
    return [c["freq"] for c in channels]


@pytest.mark.parametrize("band", ["airband", "fm", "2m", "marine", "pmr446"])
def test_noise_and_the_dc_spike_are_not_signals(bench: Callable[..., Bench], band: Any) -> None:
    b = bench(ScanSettings(band=band), dc_offset=0.1 + 0.05j)
    assert b.sweep(12 if band != "pmr446" else 60) == []
    # Also not at the highest sensitivity that can be chosen.
    b.service.set_threshold(6)
    assert b.sweep(6) == []


def test_neighboring_channels_are_told_apart(bench: Callable[..., Bench]) -> None:
    air = BANDS["airband"]
    carriers = [air.carrier(k) for k in (840, 841, 842)]
    b = bench(
        AIRBAND,
        [
            AmTone(carriers[0], 1500, 0.8, -30),
            AmTone(carriers[1], 1000, 0.8, -45),
            AmTone(carriers[2], 2500, 0.8, -35),
        ],
    )
    assert freqs(b.sweep(3)) == [round(f) for f in carriers]
    assert [c["heard"] for c in b.channels] == [3, 3, 3]
    assert [round(c["level_db"]) for c in b.channels] == pytest.approx([-30, -45, -35], abs=1.5)


@pytest.mark.parametrize("audio", [300.0, 1000.0, 2700.0])
@pytest.mark.parametrize(
    ("band", "freq"),
    [("2m", 145.2125e6), ("2m", 146.52e6), ("pmr446", 446.04375e6), ("marine", 156.8e6)],
)
def test_an_fm_signal_is_one_row(
    bench: Callable[..., Bench], band: Any, freq: float, audio: float
) -> None:
    b = bench(ScanSettings(band=band), [FmTone(freq, audio, 3.5e3, -35)])
    assert freqs(b.sweep(3)) == [freq]


def test_a_broadcast_station_is_one_row(bench: Callable[..., Bench]) -> None:
    stations = [FmTone(f, [440.0, 3000.0, 9000.0], 75e3, p) for f, p in
                ((99.7e6, -20), (99.9e6, -30), (107.9e6, -40), (87.6e6, -45))]  # fmt: skip
    b = bench(ScanSettings(band="fm"), stations)
    assert freqs(b.sweep(2)) == [87.6e6, 99.7e6, 99.9e6, 107.9e6]


def test_a_frequency_that_wobbles_stays_in_its_row() -> None:
    results = ScanResults(make_plan(BANDS["2m"]))
    source = SyntheticSource(SCAN_RATE, 0, [], noise_dbfs=-42)
    from radiokit.dsp.spectrum import psd

    for offset in (0, 2.4e3, -3e3, 1.3e3, 5e3):
        source.emitters = [Tone(145.2125e6 + offset, -30)]
        source.tune(results.plan.slices[0].center_hz)
        results.add(psd(source.generate(4 * BLOCK), SCAN_RATE, 4096), 0, 10, 0.0)
    assert [(c.freq, c.heard) for c in results.channels.values()] == [(145.2125e6, 5)]


def test_the_edge_between_slices(bench: Callable[..., Bench]) -> None:
    """Both slices see these signals. They are listed, and counted, once."""
    plan = make_plan(BANDS["airband"])
    air = plan.band
    edge = air.channel(plan.slices[3].upper_hz)
    carriers = [air.carrier(edge + k) for k in (-1, 0, 1)]
    b = bench(AIRBAND, [AmTone(f, 1000, 0.8, -35) for f in carriers])
    assert freqs(b.sweep(4)) == [round(f) for f in carriers]
    assert [(c["looks"], c["heard"]) for c in b.channels] == [(4, 4)] * 3
    fm = make_plan(BANDS["fm"])
    station = round(fm.slices[5].upper_hz / 1e5) * 1e5
    b = bench(ScanSettings(band="fm"), [FmTone(station, [500.0, 7000.0], 75e3, -25)])
    b.sweep(4)
    assert [(c["freq"], c["looks"], c["heard"]) for c in b.channels] == [(station, 4, 4)]


def test_the_ends_of_a_band(bench: Callable[..., Bench]) -> None:
    inside = [AmTone(f, 1000, 0.5, -35) for f in (118e6, 137e6)]
    outside = [AmTone(f, 1000, 0.5, -35) for f in (117.95e6, 137.05e6)]
    assert freqs(bench(AIRBAND, inside + outside).sweep()) == [118e6, 137e6]


def test_counting(bench: Callable[..., Bench]) -> None:
    station = AmTone(125e6, 1000, 0.5, -30)
    b = bench(AIRBAND, [])
    b.sweep(5)
    b.source.emitters = [station]
    b.sweep(3)
    b.source.emitters = []
    b.sweep(4)
    (c,) = b.channels
    # Looks from before it was first heard count, too.
    assert (c["freq"], c["looks"], c["heard"]) == (125e6, 12, 3)
    assert not c["active"] and not c["always"]
    assert (c["first_s"], c["last_s"]) == (6, 4)
    assert c["level_db"] < -65
    assert c["peak_db"] == pytest.approx(-30, abs=1.5)
    state = b.service.state()
    assert state["looks"] == 12
    assert state["interval_s"] == 1.0
    spectrum = state["spectrum"]
    k = int((125e6 - 118e6) / 19e6 * len(spectrum["now"]))
    assert spectrum["now"][k] < -60 and spectrum["peak"][k] == pytest.approx(-30, abs=1.5)
    assert None not in spectrum["now"]

    b.service.clear()
    b.settle()
    state = b.service.state()
    assert (state["channels"], state["looks"], state["band"]["id"]) == ([], 0, "airband")
    assert set(state["spectrum"]["peak"]) == {None}


def test_always_on(bench: Callable[..., Bench]) -> None:
    b = bench(PMR, [Tone(446.00625e6, -40)])
    assert not b.sweep(19)[0]["always"]
    assert b.sweep(1)[0]["always"]
    b.source.emitters = []
    assert not b.sweep(3)[0]["always"]


def test_a_look_with_missing_samples_does_not_count(bench: Callable[..., Bench]) -> None:
    b = bench(PMR, [Tone(446.00625e6, -40)])
    for skip in (0, 1, 3):
        b.look(0, skip=skip)
    assert b.service.state()["looks"] == 0
    b.look(0)
    assert b.service.state()["looks"] == 1


def test_results_continue_only_for_the_same_band_and_source(bench: Callable[..., Bench]) -> None:
    b = bench(PMR, [Tone(446.00625e6, -40)])
    b.sweep(3)
    b.service.begin(b.plan, "simulated")
    assert b.sweep(2)[0]["looks"] == 5
    assert b.service.state()["interval_s"] == 1.0  # the pause doesn't count
    b.service.begin(b.plan, "rtlsdr")
    b.settle()
    assert b.channels == []
    b.sweep()
    b.service.begin(make_plan(make_band(custom(446e6, 446.2e6))), "rtlsdr")
    b.settle()
    assert b.channels == []


def test_memory_is_limited(bench: Callable[..., Bench]) -> None:
    plan = make_plan(BANDS["airband"])
    results = ScanResults(plan, max_channels=20)
    from radiokit.dsp.spectrum import psd

    keep = AmTone(118.5e6, 500, 0.5, -20)
    for n in range(6):
        tones: list[Emitter] = [Tone(plan.band.carrier(20 + n + 6 * k), -35) for k in range(12)]
        source = SyntheticSource(SCAN_RATE, plan.slices[0].center_hz, [keep, *tones])
        results.add(psd(source.generate(4 * BLOCK), SCAN_RATE, 4096), 0, 10, float(n))
        assert len(results.channels) <= 20
    assert max(results.channels.values(), key=lambda c: c.heard).freq == 118.5e6
    assert results.now_db.size <= 1000


def test_a_slow_scanner_does_not_hold_up_the_engine(bench: Callable[..., Bench]) -> None:
    b = bench(PMR)
    hold = threading.Event()
    b.service._worker.call(lambda: hold.wait(10) and None)
    block = IqBlock(
        np.zeros(BLOCK, np.complex64), 0, 1e8, SCAN_RATE, 1, look=Look(0, 0, True, True)
    )
    t0 = time.perf_counter()
    for _ in range(2000):
        b.service.offer(block)
    assert time.perf_counter() - t0 < 1
    assert len(b.service._worker._queue) <= 34
    hold.set()


# -- the radio -----------------------------------------------------------------------------------
class ScanRecorder(AircraftRecorder):
    """Also remembers the results of scans, and when they came."""

    def __init__(self) -> None:
        super().__init__()
        self.scans: list[dict[str, Any]] = []
        self.scan_times: list[float] = []

    def on_scan(self, state: dict[str, Any]) -> None:
        json.dumps(state, allow_nan=False)
        self.scan_times.append(time.monotonic())
        self.scans.append(state)


class Radio:
    """An engine with a scanner and a tracker."""

    def __init__(
        self,
        folder: Path,
        factory: Callable[[SourceConfig], SampleSource] = build_source,
        config: SourceConfig = FM,
    ) -> None:
        self.out = ScanRecorder()
        self.library = RecordingLibrary(folder / "recordings", min_free_bytes=0)
        self.engine = Engine(
            self.out,
            factory,
            config,
            STATION,
            self.library,
            aircraft=AircraftService(self.out),
            scanner=ScanService(self.out),
        )
        self.engine.launch()

    @property
    def state(self) -> dict[str, Any]:
        return self.out.states[-1]

    @property
    def tuned(self) -> tuple[Any, ...]:
        s, source = self.state, self.state["source"]
        return (
            s["running"], s["scanning"], source["center_freq"], source["sample_rate"],
            source["gain"], s["receiver"]["freq"], s["receiver"]["mode"],
        )  # fmt: skip

    @property
    def scan(self) -> dict[str, Any]:
        return self.out.scans[-1]

    def status(self, status: str) -> None:
        wait_for(lambda: self.scan["status"] == status)


BEFORE = (True, False, 100.35e6, 2.048e6, 25, 100.1e6, "wbfm")
SCANNING = (True, True, *BEFORE[2:])  # what the radio goes back to, not where the tuner is
STOPPED = (False, *BEFORE[1:])


@pytest.fixture
def radio(tmp_path: Path) -> Iterator[Radio]:
    r = Radio(tmp_path)
    yield r
    r.engine.close()


def test_scanning_and_back(radio: Radio, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    radio.engine.start(FM).result(5)
    assert radio.tuned == BEFORE
    radio.engine.start_scanning(AIRBAND).result(5)
    assert radio.tuned == SCANNING
    radio.status("scanning")
    wait_for(lambda: len(radio.scan["channels"]) >= 3, 10)
    wait_for(lambda: radio.scan["interval_s"] is not None, 10)
    assert radio.scan["interval_s"] < 2  # the aim for one sweep of the airband
    assert {121.5e6} <= set(freqs(radio.scan["channels"]))
    states = len(radio.out.states)
    time.sleep(1)
    assert len(radio.out.states) == states  # hops aren't tuning changes
    gaps = np.diff(radio.out.scan_times[1:])
    assert gaps.min() > 0.45  # at most two messages a second
    radio.engine.stop_scanning().result(5)
    assert radio.tuned == BEFORE
    assert radio.state["receiver"]["squelch_db"] == -70
    radio.status("stopped")
    assert freqs(radio.scan["channels"])  # still there
    radio.engine.stop_scanning().result(5)
    assert radio.tuned == BEFORE
    assert not any("121.5" in r.getMessage() for r in caplog.records)


def test_a_stopped_radio_stops_again(radio: Radio) -> None:
    radio.engine.start_scanning(PMR).result(5)
    assert radio.state["running"] and radio.state["scanning"]
    radio.engine.stop_scanning().result(5)
    assert radio.tuned == STOPPED
    radio.engine.start_scanning(PMR).result(5)
    radio.engine.stop().result(5)
    assert radio.tuned == STOPPED
    radio.status("stopped")


def test_no_sound_and_no_rows_while_scanning(radio: Radio) -> None:
    out = radio.out
    radio.engine.start(FM).result(5)
    wait_for(lambda: len(out.rows) > 3)
    # The station of before is in this range, but nobody has asked to hear it now.
    radio.engine.start_scanning(custom(99e6, 104e6, "wbfm")).result(5)
    time.sleep(0.3)
    out.audio.clear()
    out.rows.clear()
    out.meters.clear()
    time.sleep(1)
    assert out.rows == []
    assert sum(s for s, _ in out.audio) == pytest.approx(1, abs=0.2)  # players don't run dry
    assert not any(np.frombuffer(f, np.float32, offset=16).any() for _, f in out.audio)
    assert {m["level_db"] for m in out.meters} == {None}
    radio.engine.stop_scanning().result(5)
    wait_for(lambda: len(out.rows) > 3)
    out.audio.clear()
    wait_for(lambda: any(np.frombuffer(f, np.float32, offset=16).any() for _, f in out.audio))


def test_switching_between_scanning_and_tracking(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    for first, second, back in (
        (lambda: radio.engine.start_scanning(PMR), radio.engine.start_tracking,
         radio.engine.stop_tracking),
        (radio.engine.start_tracking, lambda: radio.engine.start_scanning(PMR),
         radio.engine.stop_scanning),
    ):  # fmt: skip
        first().result(5)
        second().result(5)
        back().result(5)
        assert radio.tuned == BEFORE
    radio.engine.start_scanning(PMR).result(5)
    radio.engine.start_tracking().result(5)
    radio.engine.stop_scanning().result(5)  # it isn't: this must not end tracking
    assert radio.state["source"]["center_freq"] == 1090e6
    wait_for(lambda: radio.out.aircraft[-1]["status"] == "live")
    radio.engine.start_scanning(AIRBAND).result(5)
    radio.engine.start_scanning(PMR).result(5)
    wait_for(lambda: radio.out.aircraft[-1]["status"] == "stopped")
    radio.engine.stop_scanning().result(5)
    assert radio.tuned == BEFORE


def test_other_uses_end_scanning(radio: Radio) -> None:
    listen = ReceiverSettings(freq=145.5e6, mode="nbfm")
    uses: list[tuple[Callable[[], Any], tuple[Any, ...]]] = [
        (lambda: radio.engine.set_receiver(STATION.model_copy(update={"freq": 100.2e6})),
         (True, False, 100.35e6, 2.048e6, 25, 100.2e6, "wbfm")),
        (lambda: radio.engine.set_receiver(listen),
         (True, False, 145.75e6, 2.048e6, 25, 145.5e6, "nbfm")),
        (lambda: radio.engine.set_center(100.5e6),
         (True, False, 100.5e6, 2.048e6, 25, 100.1e6, "wbfm")),
        (lambda: radio.engine.start(FM.model_copy(update={"sample_rate": 1.024e6})),
         (True, False, 100.35e6, 1.024e6, 25, 100.1e6, "wbfm")),
    ]  # fmt: skip
    for use, expected in uses:
        radio.engine.start(FM, STATION).result(5)
        radio.engine.start_scanning(PMR).result(5)
        use().result(5)
        assert radio.tuned == expected
        radio.status("stopped")
        radio.engine.stop_scanning().result(5)  # nothing to go back to any more
        assert radio.tuned == expected


def test_listening_to_a_channel(radio: Radio) -> None:
    with pytest.raises(EngineError, match="isn't in the band"):
        radio.engine.listen_to_channel(121.5e6).result(5)
    radio.engine.start(FM, STATION.model_copy(update={"deemphasis_us": 75})).result(5)
    radio.engine.start_scanning(AIRBAND).result(5)
    wait_for(lambda: bool(radio.scan["channels"]), 10)
    radio.engine.listen_to_channel(121.5e6).result(5)
    listening = (True, False, 121.75e6, 2.4e6, 30, 121.5e6, "am")
    assert radio.tuned == listening
    receiver = radio.state["receiver"]
    assert (receiver["bandwidth_hz"], receiver["squelch_db"]) == (8e3, None)
    assert receiver["deemphasis_us"] == 75
    radio.status("stopped")
    looks = radio.scan["looks"]
    radio.engine.start_scanning(AIRBAND).result(5)  # goes on with the same list
    wait_for(lambda: radio.scan["looks"] > looks, 10)
    radio.engine.stop_scanning().result(5)
    assert radio.tuned == listening
    with pytest.raises(EngineError, match="isn't in the band"):
        radio.engine.listen_to_channel(146e6).result(5)


def test_changing_the_sensitivity_goes_on_scanning(radio: Radio) -> None:
    radio.engine.start_scanning(PMR).result(5)
    wait_for(lambda: radio.scan["looks"] > 2)
    epoch = radio.engine._epoch
    radio.engine.start_scanning(PMR.model_copy(update={"threshold_db": 20})).result(5)
    wait_for(lambda: radio.scan["threshold_db"] == 20)
    assert radio.engine._epoch == epoch
    assert radio.scan["looks"] > 2
    radio.engine.clear_scan().result(5)
    wait_for(lambda: radio.scan["looks"] < 10)
    assert radio.scan["status"] == "scanning"


def test_no_scanning_during_a_recording(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    for iq in (True, False):
        radio.engine.start_recording(iq=iq, audio=not iq).result(5)
        with pytest.raises(EngineError, match="A recording is running"):
            radio.engine.start_scanning(PMR).result(5)
        assert radio.tuned == BEFORE
        radio.engine.stop_recording().result(5)
    wait_for(lambda: len(radio.library.list()) == 2)  # they are completed in the background
    radio.engine.start_scanning(PMR).result(5)
    for iq in (True, False):
        with pytest.raises(EngineError, match="Stop scanning to record"):
            radio.engine.start_recording(iq=iq, audio=not iq).result(5)
    assert len(radio.library.list()) == 2


def test_playing_a_recording(radio: Radio) -> None:
    folder = radio.library.folder
    folder.mkdir(parents=True, exist_ok=True)
    source = SyntheticSource(1e6, 100e6, emulate_rtlsdr=True)
    with SigMFRecorder.from_source_info(folder / "fm", source.info()) as rec:
        rec.write(source.generate(1_000_000))
    play = SourceConfig(kind="recording", recording=radio.library.list()[0]["id"])
    radio.engine.start(FM).result(5)
    radio.engine.start_scanning(PMR).result(5)
    radio.engine.start(play).result(5)
    radio.status("stopped")
    with pytest.raises(EngineError, match="recording is being played"):
        radio.engine.start_scanning(PMR).result(5)
    live = SourceConfig(**radio.state["live"])
    assert live.center_freq == 100.35e6
    radio.engine.stop().result(5)
    radio.engine.start_scanning(PMR).result(5)  # from a stopped playback
    assert radio.state["source"]["kind"] == "simulated"  # so that nothing seems to be locked
    radio.engine.set_receiver(STATION).result(5)
    assert radio.tuned == BEFORE


def test_a_pass_interrupts_scanning(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.engine.start_scanning(PMR).result(5)
    wait_for(lambda: radio.scan["looks"] > 2)
    radio.engine.begin_pass(145.8e6).result(5)
    assert radio.state["recording"]["iq"] and not radio.state["scanning"]
    radio.status("paused")
    looks = radio.scan["looks"]
    with pytest.raises(EngineError, match="pass is being recorded"):
        radio.engine.start_scanning(AIRBAND).result(5)
    radio.engine.end_pass().result(5)
    assert radio.tuned == SCANNING
    radio.status("scanning")
    wait_for(lambda: radio.scan["looks"] > looks)
    radio.engine.stop_scanning().result(5)
    assert radio.tuned == BEFORE


def test_scanning_can_be_stopped_during_a_pass(radio: Radio) -> None:
    radio.engine.start(FM).result(5)
    radio.engine.start_scanning(PMR).result(5)
    radio.engine.begin_pass(145.8e6).result(5)
    radio.engine.stop_scanning().result(5)
    assert radio.state["recording"]["iq"]  # the pass goes on
    radio.status("stopped")
    radio.engine.end_pass().result(5)
    assert radio.tuned == BEFORE


class Laggy(SyntheticSource):
    """Like a dongle: for a while after a retune, samples labeled as new are still old ones."""

    LAG = round(0.014 * SCAN_RATE)

    def __init__(self, config: SourceConfig) -> None:
        # A strong signal that only the slices around it may report, and only where it is.
        super().__init__(config.sample_rate, config.center_freq, [AmTone(145e6, 1000, 0.5, -10)],
                         noise_dbfs=-42, realtime=True)  # fmt: skip
        self._heard_at = config.center_freq
        self._old = 0

    def tune(self, freq_hz: float) -> None:
        self._heard_at, self._old = self._center_freq, self.LAG
        super().tune(freq_hz)

    def generate(self, n: int) -> ComplexArray:
        old = min(n, self._old)
        self._old -= old
        parts = []
        for count, freq in ((old, self._heard_at), (n - old, self.center_freq)):
            label, self._center_freq = self._center_freq, freq
            parts.append(super().generate(count))
            self._center_freq = label
        return np.concatenate(parts)


def test_a_slow_tuner_causes_no_ghosts(tmp_path: Path) -> None:
    radio = Radio(tmp_path, Laggy)
    try:
        radio.engine.start_scanning(ScanSettings(band="2m")).result(5)
        wait_for(lambda: radio.scan["looks"] >= 12, 15)
        assert freqs(radio.scan["channels"]) == [145e6]
    finally:
        radio.engine.close()


class Dongle(FakeRtlSdr):
    """A pretend dongle that may refuse a frequency, or be unplugged."""

    refuse_above = 1e12

    def set_center_freq(self, freq: float) -> None:
        if freq > self.refuse_above:
            raise OSError(-1, "could not set the frequency")
        super().set_center_freq(freq)


@pytest.fixture
def dongles(tmp_path: Path) -> Iterator[tuple[Radio, list[Dongle]]]:
    made: list[Dongle] = []

    def factory(c: SourceConfig) -> SampleSource:
        def connect() -> Dongle:
            if made and made[-1].max_callbacks == 0:
                raise RuntimeError("no RTL-SDR found")
            made.append(Dongle(callback_interval_s=0.01))
            return made[-1]

        return RtlSdrSource(
            c.center_freq, c.sample_rate, c.gain, ppm=c.ppm, sdr_factory=connect, read_timeout_s=1
        )

    radio = Radio(tmp_path, factory, FM.model_copy(update={"kind": "rtlsdr"}))
    yield radio, made
    radio.engine.close()
    assert not any(name == "bias_tee" and on for d in made for name, on in d.calls)


def test_the_dongle_hops_and_goes_back(dongles: tuple[Radio, list[Dongle]]) -> None:
    radio, made = dongles
    radio.engine.start(FM.model_copy(update={"kind": "rtlsdr"})).result(5)
    radio.engine.start_scanning(AIRBAND).result(5)
    centers = [s.center_hz for s in make_plan(BANDS["airband"]).slices]
    wait_for(lambda: len(made[-1].calls) > 25, 10)
    tuned = [f for name, f in made[-1].calls if name == "center_freq"]
    assert tuned[:12] == [*centers, *centers[:2]]
    assert dict(made[-1].calls)["gain"] == 29.7
    radio.engine.set_gain(20).result(5)  # is for scanning, and remembered for it
    radio.engine.set_ppm(3).result(5)  # is for the dongle
    assert radio.state["scanning"]
    radio.engine.stop_scanning().result(5)
    calls = dict(made[-1].calls)
    assert (calls["center_freq"], calls["gain"], calls["ppm"]) == (100.35e6, 25.4, 3)
    radio.engine.start_scanning(AIRBAND).result(5)
    assert dict(made[-1].calls)["gain"] == 19.7
    assert all(d.closed for d in made[:-1])


def test_a_refused_frequency_ends_scanning(dongles: tuple[Radio, list[Dongle]]) -> None:
    radio, made = dongles
    for running in (True, False):
        if running:
            radio.engine.start(FM.model_copy(update={"kind": "rtlsdr"})).result(5)
        else:
            radio.engine.stop().result(5)
        radio.engine.start_scanning(AIRBAND).result(5)
        made[-1].refuse_above = 130e6
        wait_for(lambda: not radio.state["scanning"], 10)
        wait_for(lambda: radio.scan["problem"] is not None)
        assert "refused a frequency" in radio.scan["problem"]
        wait_for(lambda r=running: radio.tuned == (r, *BEFORE[1:]))  # type: ignore[misc]
        assert radio.state["error"] is None
        radio.engine.start_scanning(PMR).result(5)
        wait_for(lambda: radio.scan["problem"] is None)
        radio.engine.stop_scanning().result(5)


def test_unplugged_while_scanning(dongles: tuple[Radio, list[Dongle]]) -> None:
    radio, made = dongles
    # It may show when the next frequency is set, or because no more samples come.
    for by_tuning in (True, False):
        radio.engine.start(FM.model_copy(update={"kind": "rtlsdr"})).result(5)
        radio.engine.start_scanning(AIRBAND).result(5)
        dongle = made[-1]
        if by_tuning:
            dongle.refuse_above = 0
        else:
            dongle.cancelled.set()
        dongle.max_callbacks = 0
        wait_for(lambda: radio.state["error"] is not None, 10)
        assert radio.state["error"]["code"] == "device_lost"
        assert radio.tuned == STOPPED
        radio.status("stopped")
        dongle.max_callbacks = None  # plugged in again


def test_an_engine_without_a_scanner(tmp_path: Path) -> None:
    engine = Engine(ScanRecorder(), config=FM, library=RecordingLibrary(tmp_path))
    engine.launch()
    with pytest.raises(EngineError, match="not available"):
        engine.start_scanning(PMR).result(5)
    engine.clear_scan().result(5)
    engine.close()


# -- simulation ----------------------------------------------------------------------------------
def test_simulated_stations_keep_to_their_schedule() -> None:
    stations = [e for e in default_scene() if isinstance(e, Intermittent)]
    assert len(stations) >= 4
    air = BANDS["airband"]
    numbers = sorted(air.channel(e.freq) for e in stations)
    assert 1 in np.diff(numbers)  # some are neighbors
    assert all(abs(air.carrier(air.channel(e.freq)) - e.freq) < 1 for e in stations)
    for e in stations:
        t = np.arange(0, 60, 0.01)
        on = e.on(t)
        assert 0.05 < on.mean() < 0.6
        assert np.array_equal(on, np.concatenate([e.on(t[:777]), e.on(t[777:])]))
        assert np.array_equal(np.abs(e.baseband(t)) > 0, on)


# -- over the network ----------------------------------------------------------------------------
def test_commands(port: int) -> None:
    with ws(port) as conn:
        hello = json.loads(conn.recv(timeout=5))
        assert [b["id"] for b in hello["scanner"]["bands"]] == list(BANDS)
        assert until(conn, "scan")["status"] == "stopped"
        assert not request(conn, cmd="scan")["ok"]
        wide = {"band": "custom", "start_hz": 100e6, "stop_hz": 200e6, "mode": "am"}
        assert "MHz wide" in request(conn, cmd="scan", settings=wide)["error"]["message"]
        assert request(conn, cmd="scan", settings={"band": "airband"})["ok"]
        for _ in range(12):
            state = until(conn, "scan")
            if state["channels"]:
                break
        assert state["status"] == "scanning"
        assert request(conn, cmd="scan_listen", freq=121.5e6)["ok"]
        assert request(conn, cmd="scan_clear")["ok"]
        assert request(conn, cmd="scan", settings=None)["ok"]
    with ws(port) as conn:  # a browser that comes later gets the results
        assert until(conn, "scan")["band"]["id"] == "airband"
