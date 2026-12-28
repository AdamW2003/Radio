"""Engine, waterfall rows, protocol and slow-client handling (no network, no browser)."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import numpy as np
import pytest

from fake_rtlsdr import FakeRtlSdr

pytest.importorskip("fastapi", reason="needs the 'ui' extra")

from pydantic import ValidationError

from radiokit.config import RadioSettings
from radiokit.config.presets import load_presets
from radiokit.device import LibrtlsdrUnavailableError
from radiokit.dsp.types import ComplexArray
from radiokit.server.config import (
    SourceConfig,
    SpectrumSettings,
    block_size_for,
    preset_summary,
    receiver_for,
)
from radiokit.server.engine import Engine, EngineError
from radiokit.server.hub import ROW_WINDOW, ClientChannel, Hub
from radiokit.server.protocol import (
    AUDIO_HEADER,
    ROW_HEADER,
    WIRE_DB_MAX,
    WIRE_DB_MIN,
    Ack,
    Start,
    encode_row,
    parse_command,
)
from radiokit.server.receiver import ReceiverSettings, channel_fits
from radiokit.server.spectrum import RowMaker
from radiokit.server.workers import BlockWorker, IqBlock
from radiokit.sources import RtlSdrSource, SyntheticSource, Tone
from radiokit.sources.base import SampleSource

FS = 1.024e6
SIM = SourceConfig(kind="simulated", center_freq=100e6, sample_rate=FS)


class Recorder:
    """An EngineListener that remembers everything."""

    def __init__(self) -> None:
        self.rows: list[tuple[int, bytes]] = []
        self.states: list[dict[str, Any]] = []
        self.audio: list[tuple[float, bytes]] = []
        self.meters: list[dict[str, Any]] = []
        self.stats: list[dict[str, Any]] = []

    def on_row(self, seq: int, frame: bytes) -> None:
        self.rows.append((seq, frame))

    def on_audio(self, seconds: float, frame: bytes) -> None:
        self.audio.append((seconds, frame))

    def on_meter(self, meter: dict[str, Any]) -> None:
        json.dumps(meter)
        self.meters.append(meter)

    def on_state(self, state: dict[str, Any]) -> None:
        json.dumps(state)  # must be serializable
        self.states.append(state)

    def on_stats(self, stats: dict[str, Any]) -> None:
        json.dumps(stats)
        self.stats.append(stats)


def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


def decode(frame: bytes) -> tuple[dict[str, Any], np.ndarray]:
    kind, version, epoch, seq, center, rate, lo, hi, nfft = ROW_HEADER.unpack_from(frame)
    assert (kind, version) == (1, 1)
    levels = lo + np.frombuffer(frame, np.uint8, offset=ROW_HEADER.size) / 255 * (hi - lo)
    assert levels.size == nfft
    return {"epoch": epoch, "seq": seq, "center": center, "rate": rate}, levels


def peak_freq(frame: bytes) -> float:
    head, levels = decode(frame)
    k = int(np.argmax(levels))
    return float(head["center"] + (k - levels.size // 2) * head["rate"] / levels.size)


def tone_source(config: SourceConfig) -> SampleSource:
    return SyntheticSource(
        config.sample_rate, config.center_freq, [Tone(100.2e6)], noise_dbfs=-60, realtime=True
    )


@pytest.fixture
def out() -> Recorder:
    return Recorder()


@pytest.fixture
def make_engine(out: Recorder) -> Iterator[Callable[..., Engine]]:
    engines: list[Engine] = []

    def make(factory: Callable[[SourceConfig], SampleSource] = tone_source) -> Engine:
        engine = Engine(out, source_factory=factory)
        engine.launch()
        engines.append(engine)
        return engine

    yield make
    for e in engines:
        e.close()


# -- configuration ---------------------------------------------------------------------------
def test_blocks_are_short_and_whole_usb_transfers() -> None:
    for rate in (250e3, 1.024e6, 2.4e6, 3.2e6):
        n = block_size_for(rate)
        assert n % 8192 == 0
        assert n / rate <= max(0.017, 8192 / rate)


def test_presets_tune_the_hardware_off_to_the_side() -> None:
    presets = {n: preset_summary(p) for n, p in load_presets().items()}
    airband = presets["airband"]
    assert airband["receiver"]["mode"] == "am"
    assert presets["fm_broadcast_us"]["receiver"]["deemphasis_us"] == 75
    assert presets["fm_broadcast"]["source"]["center_freq"] == 100.35e6  # clear of the DC spike
    assert presets["adsb_1090"]["receiver"] is None
    assert airband["freq"] == 121.5e6
    assert airband["source"]["center_freq"] == 121.7e6  # preset has lo_offset_hz = 200k
    radio = SourceConfig(kind="simulated", **airband["source"]).to_radio()
    assert radio.lo_offset_hz == 0  # never shifted digitally: that would wrap the band edges
    assert radio.bias_tee is False


def test_a_plain_frequency_is_received_clear_of_the_dc_spike() -> None:
    """``radio ui -f 100.1M``, without a preset."""
    for freq, mode in ((100.1e6, "wbfm"), (145.8e6, "nbfm")):
        receiver = receiver_for(None, freq)
        assert receiver is not None
        assert (receiver.freq, receiver.mode) == (freq, mode)
        config = SourceConfig.from_radio("rtlsdr", RadioSettings(center_freq=freq), receiver)
        assert abs(config.center_freq - freq) > receiver.bandwidth / 2
        assert channel_fits(freq, receiver.bandwidth, config.center_freq, config.sample_rate)


@pytest.mark.parametrize(
    "bad",
    [
        {"sample_rate": 500e3},
        {"center_freq": float("nan")},
        {"center_freq": 5e9},
        {"center_freq": 7.1e6},  # needs direct sampling
        {"ppm": 5000},
        {"gain": "loud"},
        {"device_index": -1},
        {"bias_tee": True},
    ],
)
def test_invalid_source_settings_are_rejected(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        SourceConfig(kind="rtlsdr", **bad)


# -- protocol --------------------------------------------------------------------------------
def test_row_encoding() -> None:
    db = np.array([WIRE_DB_MIN - 50, WIRE_DB_MIN, -60.0, WIRE_DB_MAX, WIRE_DB_MAX + 5])
    frame = encode_row(db, 2**32 + 3, 433.92e6, 2.4e6, 70000)
    assert len(frame) == 48 + 5
    head, levels = decode(frame)
    assert head == {"epoch": 70000 % 65536, "seq": 3, "center": 433.92e6, "rate": 2.4e6}
    assert levels == pytest.approx(
        [WIRE_DB_MIN, WIRE_DB_MIN, -60, WIRE_DB_MAX, WIRE_DB_MAX], abs=0.3
    )


def test_commands_are_validated() -> None:
    ok = parse_command('{"cmd":"start","id":1,"source":{"kind":"simulated"}}')
    assert isinstance(ok, Start)
    assert parse_command('{"cmd":"ack","seq":5}') == Ack(cmd="ack", seq=5)
    for bad in (
        "",
        "[]",
        "null",
        '{"cmd":"reboot","id":1}',
        '{"cmd":"stop"}',
        '{"cmd":"stop","id":1,"extra":true}',
        '{"cmd":"center","id":1,"center_freq":1e999}',
        '{"cmd":"center","id":1,"center_freq":-1}',
        '{"cmd":"spectrum","id":1,"settings":{"nfft":1000}}',
        '{"cmd":"spectrum","id":1,"settings":{"nfft":1024,"rows_per_s":1e6}}',
        '{"cmd":"start","id":1,"source":{"kind":"file"}}',
        '{"cmd":"ack","seq":-1}',
        '{"cmd":"receiver","id":1,"settings":{"freq":1e8,"mode":"wbfm","bandwidth_hz":5}}',
        '{"cmd":"receiver","id":1,"settings":{"freq":1e8,"mode":"cw"}}',
        '{"cmd":"receiver","id":1,"settings":{"freq":1e8,"deemphasis_us":60}}',
        '{"cmd":"gain","id":1,"gain":"max"}',
        '{"cmd":"ppm","id":1,"ppm":1000}',
    ):
        with pytest.raises(ValidationError):
            parse_command(bad)


# -- rows ------------------------------------------------------------------------------------
def blocks(x: ComplexArray, sizes: list[int], center: float = 100e6) -> Iterator[IqBlock]:
    i = k = 0
    while i < x.size:
        n = min(sizes[k % len(sizes)], x.size - i)
        yield IqBlock(x[i : i + n], i, center, FS, 1)
        i, k = i + n, k + 1


def test_rows_do_not_depend_on_block_size() -> None:
    x = SyntheticSource(FS, 100e6, [Tone(100.2e6)]).generate(300_000)
    results = []
    for sizes in ([300_000], [16384], [1, 777, 8192, 50_001]):
        maker = RowMaker(SpectrumSettings(nfft=1024))
        results.append([f for b in blocks(x, sizes) for _, f in maker.process(b)])
    assert len(results[0]) == 8  # 0.29 s at 30 rows/s
    assert results[0] == results[1] == results[2]


@pytest.mark.parametrize("nfft", [512, 4096, 16384])
@pytest.mark.parametrize("rows_per_s", [5, 30, 100])
def test_speed_is_exact_for_every_fft_size(nfft: int, rows_per_s: float) -> None:
    """Also when an FFT frame is longer than a row (16384 bins at 100 rows/s)."""
    maker = RowMaker(SpectrumSettings(nfft=nfft, rows_per_s=rows_per_s))
    x = np.zeros(int(FS), dtype=np.complex64)
    n = sum(1 for b in blocks(x, [16384]) for _ in maker.process(b))
    assert n == pytest.approx(rows_per_s, abs=2)


def test_a_row_never_mixes_two_frequencies() -> None:
    maker = RowMaker(SpectrumSettings(nfft=1024, rows_per_s=30))
    src = SyntheticSource(FS, 100e6, [Tone(100.2e6)], noise_dbfs=-60)
    frames = []
    for i in range(20):
        if i == 10:
            src.tune(100.3e6)
        block = IqBlock(src.generate(10_000), i * 10_000, src.center_freq, FS, 1)
        frames += [f for _, f in maker.process(block)]
    assert {decode(f)[0]["center"] for f in frames} == {100e6, 100.3e6}
    for f in frames:  # the carrier stays put, and there is only one of it
        assert peak_freq(f) == pytest.approx(100.2e6, abs=FS / 1024)
        assert np.count_nonzero(decode(f)[1] > -50) <= 5


def test_a_gap_discards_the_partial_row() -> None:
    maker = RowMaker(SpectrumSettings(nfft=1024, rows_per_s=30))
    x = SyntheticSource(FS, 100e6, [Tone(100.2e6)], noise_dbfs=None).generate(80_000)
    out = list(maker.process(IqBlock(x[:30_000], 0, 100e6, FS, 1)))
    out += maker.process(IqBlock(x[35_123:], 35_123, 100e6, FS, 1))
    assert len(out) == 1  # 30k + 44.9k samples would be 2 rows of 34k if spliced together
    assert np.count_nonzero(decode(out[0][1])[1] > -70) <= 5


# -- workers ---------------------------------------------------------------------------------
def test_worker_that_falls_behind_skips_the_oldest_blocks() -> None:
    gate, seen = threading.Event(), []

    def handler(block: IqBlock) -> None:
        gate.wait(5)
        seen.append(block.sample_index)

    worker = BlockWorker("test", handler, max_blocks=3)
    worker.start()
    x = np.zeros(1, dtype=np.complex64)
    worker.offer(IqBlock(x, 0, 0, 1, 1))
    wait_for(lambda: not worker._queue)
    t = time.monotonic()
    for i in range(1, 11):
        worker.offer(IqBlock(x, i, 0, 1, 1))
    assert time.monotonic() - t < 0.5  # never waits for the handler
    gate.set()
    worker.stop()
    assert seen == [0, 8, 9, 10]
    assert worker.skipped == 7


def test_worker_survives_a_failing_block() -> None:
    seen = []

    def handler(block: IqBlock) -> None:
        if block.sample_index == 1:
            raise ValueError("bad block")
        seen.append(block.sample_index)

    worker = BlockWorker("test", handler, max_blocks=8)
    worker.start()
    for i in range(3):
        worker.offer(IqBlock(np.zeros(1, dtype=np.complex64), i, 0, 1, 1))
    worker.stop()
    assert seen == [0, 2]
    assert worker.errors == 1


# -- engine ----------------------------------------------------------------------------------
def test_engine_streams_labelled_rows(make_engine: Callable[..., Engine], out: Recorder) -> None:
    engine = make_engine()
    engine.start(SIM).result(5)
    wait_for(lambda: len(out.rows) >= 20 and bool(out.stats))
    seqs = [s for s, _ in out.rows]
    assert seqs == list(range(len(seqs)))
    assert all(peak_freq(f) == pytest.approx(100.2e6, abs=FS / 4096) for _, f in out.rows)
    assert out.states[-1]["running"] is True
    assert out.stats[-1]["dropped_samples"] == 0
    engine.stop().result(5)
    assert out.states[-1]["running"] is False


def test_tuning_and_restarting(make_engine: Callable[..., Engine], out: Recorder) -> None:
    engine = make_engine()
    engine.set_center(100.1e6).result(5)  # allowed while stopped
    assert out.states[-1]["source"]["center_freq"] == 100.1e6
    engine.start(SIM).result(5)
    engine.set_center(100.3e6).result(5)
    engine.start(SIM.model_copy(update={"sample_rate": 2.048e6})).result(5)
    engine.set_spectrum(SpectrumSettings(nfft=1024, rows_per_s=60)).result(5)
    wait_for(lambda: bool(out.rows) and decode(out.rows[-1][1])[1].size == 1024)
    head, _ = decode(out.rows[-1][1])
    assert (head["rate"], head["center"], head["epoch"]) == (2.048e6, 100e6, 2)
    assert all(peak_freq(f) == pytest.approx(100.2e6, abs=2000) for _, f in out.rows)


def fake_dongle(fake: FakeRtlSdr) -> Callable[[SourceConfig], SampleSource]:
    return lambda c: RtlSdrSource(
        c.center_freq, c.sample_rate, sdr_factory=lambda: fake, read_timeout_s=0.5
    )


@pytest.mark.parametrize("end", [{"fail_after": 5}, {"max_callbacks": 5}])
def test_unplugging_is_reported(
    make_engine: Callable[..., Engine], out: Recorder, end: dict[str, int]
) -> None:
    """Whether the USB read fails or just ends, the engine reports it and can start again."""
    fake = FakeRtlSdr(callback_interval_s=0.005, **end)
    engine = make_engine(fake_dongle(fake))
    engine.start(SIM).result(5)
    wait_for(lambda: out.states[-1]["error"] is not None)
    assert out.states[-1]["error"]["code"] == "device_lost"
    assert out.states[-1]["running"] is False
    assert fake.closed
    engine._factory = tone_source
    engine.start(SIM).result(5)
    assert out.states[-1]["error"] is None


@pytest.mark.parametrize("states_too", [False, True])
def test_an_unexpected_error_stops_the_radio_and_not_the_engine(
    make_engine: Callable[..., Engine],
    out: Recorder,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    states_too: bool,
) -> None:
    def fail(message: dict[str, Any]) -> None:
        raise ZeroDivisionError("a bug")

    engine = make_engine()
    engine.start(SIM).result(5)
    with monkeypatch.context() as broken:
        if states_too:  # not even that it has stopped can be said
            broken.setattr(out, "on_state", fail)
        broken.setattr(out, "on_stats", fail)
        wait_for(lambda: "the engine failed" in caplog.text)
        engine._submit(lambda: None).result(5)
    engine.set_spectrum(SpectrumSettings()).result(5)  # (tells the state again)
    state = out.states[-1]
    assert not state["running"]
    assert state["error"] == {"code": "internal", "message": "Something went wrong: a bug"}
    n = len(out.stats)
    engine.start(SIM).result(5)
    wait_for(lambda: len(out.stats) > n)
    assert out.states[-1]["running"] and out.states[-1]["error"] is None


def _errno(code: int) -> RuntimeError:
    exc = RuntimeError("could not open RTL-SDR #0")
    exc.__cause__ = OSError(code, "usb")
    return exc


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (LibrtlsdrUnavailableError("no library"), "no_driver"),
        (RuntimeError("no RTL-SDR found. Is it plugged in?"), "no_device"),
        (_errno(-6), "device_busy"),
        (_errno(-3), "no_permission"),
        (RuntimeError("something else"), "open_failed"),
    ],
)
def test_open_failures_have_codes(
    make_engine: Callable[..., Engine], out: Recorder, exc: Exception, code: str
) -> None:
    def refuse() -> Any:
        raise exc

    engine = make_engine(lambda c: RtlSdrSource(c.center_freq, FS, sdr_factory=refuse))
    with pytest.raises(EngineError) as info:
        engine.start(SIM).result(5)
    assert info.value.code == code
    assert out.states[-1]["error"]["code"] == code


def test_close_releases_the_dongle(out: Recorder) -> None:
    fake = FakeRtlSdr(callback_interval_s=0.005)
    engine = Engine(out, source_factory=fake_dongle(fake))
    engine.launch()
    engine.start(SIM).result(5)
    wait_for(lambda: bool(out.rows))
    engine.close()
    assert fake.closed
    assert fake.cancelled.is_set()
    engine.close()  # idempotent
    with pytest.raises(EngineError):
        engine.stop().result(1)


def test_every_command_is_answered_when_the_engine_closes(
    out: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = Engine(out, source_factory=tone_source)
    engine.launch()
    busy, go_on = threading.Event(), threading.Event()

    def wait() -> None:
        busy.set()
        assert go_on.wait(10)

    engine._submit(wait)
    assert busy.wait(5)
    waiting, given_up = engine.stop(), engine.stop()
    assert given_up.cancel()
    put = engine._commands.put_nowait

    def put_late(command: Any) -> None:
        """The engine ends between the look at whether it is closing and this."""
        monkeypatch.setattr(engine._commands, "put_nowait", put)
        engine._closing = True
        go_on.set()
        engine.close()
        put(command)

    monkeypatch.setattr(engine._commands, "put_nowait", put_late)
    late = engine.stop()
    for command in (waiting, late, engine.stop()):
        with pytest.raises(EngineError) as info:
            command.result(1)
        assert info.value.code == "closing"


def test_blocks_queued_before_a_retune_keep_their_frequency() -> None:
    fake = FakeRtlSdr(callback_interval_s=0.001)
    src = RtlSdrSource(100e6, 2.4e6, sdr_factory=lambda: fake, queue_seconds=1.0)
    with src:
        gen = src.stream(8192)
        next(gen)
        time.sleep(0.05)  # let the queue fill
        src.tune(101e6)
        assert src.center_freq == 101e6
        seen = []
        for _ in range(300):
            next(gen)
            seen.append(src.block_center_freq)
            if seen[-1] == 101e6:
                break
        gen.close()
    assert seen.count(100e6) >= 10
    assert seen[-1] == 101e6


# -- tuning ----------------------------------------------------------------------------------
def test_tuning_moves_the_hardware_only_when_needed(
    make_engine: Callable[..., Engine], out: Recorder
) -> None:
    engine = make_engine()
    engine.start(SIM, ReceiverSettings(freq=100.2e6, mode="nbfm")).result(5)
    now = lambda: (out.states[-1]["receiver"]["freq"], out.states[-1]["source"]["center_freq"])  # noqa: E731
    tune = lambda f: engine.set_receiver(ReceiverSettings(freq=f, mode="nbfm")).result(5)  # noqa: E731
    tune(99.6e6)
    assert now() == (99.6e6, 100e6)
    tune(145.8e6)  # out of band: received to one side of the DC spike
    assert now() == (145.8e6, 145.8e6 + 250e3)
    engine.set_center(145.7e6).result(5)
    assert now() == (145.8e6, 145.7e6)  # still in the band, so listening goes on
    engine.set_center(433e6).result(5)
    assert now() == (433.1e6, 433e6)
    engine.start(SIM).result(5)  # keeps listening, so the requested center has to give way
    assert now() == (433.1e6, 433.1e6 + 250e3)


def test_changing_mode_near_the_band_edge_moves_the_hardware(
    make_engine: Callable[..., Engine], out: Recorder
) -> None:
    engine = make_engine()
    engine.start(SIM, ReceiverSettings(freq=100.5e6, mode="nbfm")).result(5)
    assert out.states[-1]["source"]["center_freq"] == 100e6
    engine.set_receiver(ReceiverSettings(freq=100.5e6, mode="wbfm")).result(5)
    s = out.states[-1]
    assert channel_fits(100.5e6, 200e3, s["source"]["center_freq"], FS)


# -- tuner controls --------------------------------------------------------------------------
DONGLE = SourceConfig(kind="rtlsdr", center_freq=100e6, sample_rate=FS)


def test_gain_ppm_and_bias_tee(make_engine: Callable[..., Engine], out: Recorder) -> None:
    fake = FakeRtlSdr(callback_interval_s=0.005)
    engine = make_engine(fake_dongle(fake))
    engine.start(DONGLE).result(5)
    assert out.states[-1]["tuner"]["gains_db"][-1] == 49.6
    engine.set_gain(30).result(5)
    assert out.states[-1]["tuner"]["gain_db"] == 29.7  # nearest valid step
    assert out.states[-1]["source"]["gain"] == 29.7
    engine.set_gain("auto").result(5)
    assert out.states[-1]["tuner"]["gain_db"] is None
    for ppm in (3, 0, 0):
        engine.set_ppm(ppm).result(5)
    assert [v for name, v in fake.calls if name == "ppm"] == [3, 0]  # "no change" isn't sent

    with pytest.raises(EngineError, match="confirmed"):
        engine.set_bias_tee(True).result(5)
    assert fake.bias_tee is False
    engine.set_bias_tee(True, confirmed=True).result(5)
    assert fake.bias_tee is True
    assert out.states[-1]["tuner"]["bias_tee"] is True


def test_bias_tee_survives_a_rate_change_but_not_a_stop(
    make_engine: Callable[..., Engine], out: Recorder
) -> None:
    fakes: list[FakeRtlSdr] = []

    def factory(c: SourceConfig) -> SampleSource:
        fakes.append(FakeRtlSdr(callback_interval_s=0.005))
        return fake_dongle(fakes[-1])(c)

    engine = make_engine(factory)
    engine.start(DONGLE).result(5)
    engine.set_bias_tee(True, confirmed=True).result(5)
    engine.start(DONGLE.model_copy(update={"sample_rate": 2.048e6})).result(5)
    assert [f.bias_tee for f in fakes] == [False, True]
    engine.stop().result(5)
    engine.start(DONGLE).result(5)
    assert [f.bias_tee for f in fakes] == [False, False, False]


def test_a_refused_setting_reopens_the_dongle(
    make_engine: Callable[..., Engine], out: Recorder
) -> None:
    """pyrtlsdr closes the device when a setting fails, which would hang while receiving."""
    fakes: list[FakeRtlSdr] = []

    class Picky(FakeRtlSdr):
        def set_freq_correction(self, ppm: int) -> None:
            self.close()
            raise OSError(-9, "Could not set freq. offset")

    def factory(c: SourceConfig) -> SampleSource:
        fakes.append(Picky(callback_interval_s=0.005))
        return fake_dongle(fakes[-1])(c)

    engine = make_engine(factory)
    engine.start(DONGLE).result(5)
    with pytest.raises(EngineError) as info:
        engine.set_ppm(5).result(5)
    assert info.value.code == "rejected"
    assert len(fakes) == 2
    assert fakes[0].closed
    assert not fakes[0].hung
    state = out.states[-1]
    assert (state["running"], state["error"], state["source"]["ppm"]) == (True, None, 0)


def test_simulated_radio_has_no_tuner_controls(
    make_engine: Callable[..., Engine], out: Recorder
) -> None:
    engine = make_engine()
    engine.start(SIM).result(5)
    assert out.states[-1]["tuner"] is None
    for request in (engine.set_gain(20), engine.set_bias_tee(True, True), engine.set_ppm(1)):
        with pytest.raises(EngineError):
            request.result(5)


# -- audio out of the engine -------------------------------------------------------------------
def test_engine_audio_and_meter(make_engine: Callable[..., Engine], out: Recorder) -> None:
    engine = make_engine()
    engine.start(SIM, ReceiverSettings(freq=100.2e6, mode="nbfm")).result(5)
    wait_for(lambda: sum(s for s, _ in out.audio) > 0.5 and len(out.meters) >= 3)
    seqs = []
    for seconds, frame in out.audio:
        kind, version, epoch, seq, rate, n = AUDIO_HEADER.unpack_from(frame)
        assert (kind, version, epoch, rate) == (2, 1, 1, 48_000)
        assert len(frame) == AUDIO_HEADER.size + 4 * n
        assert seconds == n / 48_000
        seqs.append(seq)
    assert seqs == list(range(len(seqs)))
    assert out.meters[-1]["level_db"] == pytest.approx(-20, abs=0.5)  # Tone's default power
    assert out.meters[-1]["clipped"] == 0


def test_audio_goes_first_and_only_to_listeners() -> None:
    async def scenario() -> None:
        hub, a, b = Hub(), *(ClientChannel(asyncio.get_running_loop()) for _ in range(2))
        hub.connect(a)
        hub.connect(b)
        a.listen(True)
        for i in range(10):
            hub.on_row(i, b"row")
        hub.on_audio(0.01, b"audio")
        assert await a.next_messages() == [b"audio"] + [b"row"] * 4
        hub.on_audio(0.01, b"more")
        assert await a.next_messages() == [b"more"] + [b"row"] * 4
        assert await b.next_messages() == [b"row"] * 4
        for i in range(500):  # a stalled listener keeps only the latest second
            hub.on_audio(0.01, b"%d" % i)
        assert len(a._audio) == pytest.approx(100, abs=1)
        assert b"499" in await a.next_messages()
        a.listen(False)
        hub.on_audio(0.01, b"late")
        assert not a._audio

    asyncio.run(scenario())


# -- slow browsers ---------------------------------------------------------------------------
def test_a_client_that_stops_reading_only_loses_old_rows() -> None:
    async def scenario() -> None:
        hub, client = Hub(), ClientChannel(asyncio.get_running_loop())
        hub.connect(client)
        for i in range(ROW_WINDOW):
            hub.on_row(i, b"%d" % i)
        first = [m for _ in range(ROW_WINDOW // 4) for m in await client.next_messages()]
        assert len(first) == ROW_WINDOW
        for i in range(ROW_WINDOW, 1000):  # nothing acknowledged: all of these must wait
            hub.on_row(i, b"%d" % i)
            hub.on_stats({"type": "stats", "n": i})
        assert len(client._rows) <= 32
        pushed = await client.next_messages()
        assert pushed == ['{"type": "stats", "n": 999}']  # status still gets through, latest only
        client.ack(ROW_WINDOW - 1)
        rest = [m for _ in range(8) for m in await client.next_messages()]
        assert rest[-1] == b"999"  # back in the present at once
        assert client.skipped_rows == 1000 - ROW_WINDOW - len(rest)

    asyncio.run(scenario())


def test_bogus_acknowledgements_are_harmless() -> None:
    async def scenario() -> None:
        client = ClientChannel(asyncio.get_running_loop())
        client.ack(12345)
        for i in range(ROW_WINDOW * 2):
            client.put_row(i, b"x")
        for _ in range(ROW_WINDOW // 4):
            await client.next_messages()
        client.ack(99999)
        assert len(client._in_flight) == ROW_WINDOW

    asyncio.run(scenario())


# -- long-running sources --------------------------------------------------------------------
def test_history_stays_bounded() -> None:
    maker = RowMaker(SpectrumSettings(nfft=512, rows_per_s=100))
    for b in blocks(np.zeros(500_000, dtype=np.complex64), [8192]):
        list(maker.process(b))
    assert maker._builder is not None
    assert len(maker._builder.row_times) == 1
    src = SyntheticSource()
    src.stats.max_drop_events = 3
    for i in range(10):
        src.stats.record_drop(i, 100)
    assert [e.sample_index for e in src.stats.drop_events] == [7, 8, 9]
    assert src.stats.dropped_samples == 1000
