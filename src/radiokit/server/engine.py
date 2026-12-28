"""The engine: sole owner and consumer of the sample source.

One thread pulls blocks from the source and offers each to the workers' bounded queues.
Requests from browsers arrive as commands that run on that same thread *between* blocks, so
nothing else ever touches the source and a block never straddles a settings change made here.

The engine does no DSP and never waits for a worker, a browser or the event loop, so the only
thing that can delay reading the source is the source itself.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Generator
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Protocol

import numpy as np

from radiokit.adsb.demod import FREQ_HZ as ADSB_HZ
from radiokit.adsb.demod import SAMPLE_RATE as ADSB_RATE
from radiokit.ais.demod import CHANNELS as AIS_CHANNELS
from radiokit.ais.demod import FREQ_HZ as AIS_HZ
from radiokit.ais.demod import SAMPLE_RATE as AIS_RATE
from radiokit.device import TUNER_FREQ_RANGE, LibrtlsdrUnavailableError
from radiokit.dsp.power import estimate_snr_db
from radiokit.dsp.types import ComplexArray
from radiokit.meteors.channel import LISTEN_RATE, listening_center
from radiokit.meteors.transmitters import Transmitter
from radiokit.sensors.bands import BANDS as SENSOR_BANDS
from radiokit.sensors.bands import GAIN_DB as SENSOR_GAIN_DB
from radiokit.sensors.bands import RATE as SENSOR_RATE
from radiokit.sensors.bands import Band
from radiokit.sensors.rtl433 import INSTALL_HINT
from radiokit.server.aircraft import AircraftService
from radiokit.server.balloonplan import Hunt
from radiokit.server.balloons import BalloonService
from radiokit.server.config import (
    ADSB_GAIN_DB,
    AIS_GAIN_DB,
    BALLOON_GAIN_DB,
    BLOCK_S,
    SourceConfig,
    SourceKind,
    SpectrumSettings,
    block_size_for,
    build_source,
    check_center_freq,
)
from radiokit.server.echoes import ECHO_GAIN_DB, EchoService, Listening, listening_receiver
from radiokit.server.packets import PacketService
from radiokit.server.protocol import encode_audio
from radiokit.server.rds import RdsService
from radiokit.server.receiver import (
    AUDIO_RATE,
    AudioChunk,
    Receiver,
    ReceiverSettings,
    channel_fits,
    place_center,
)
from radiokit.server.recorder import Recording
from radiokit.server.recordings import RecordingLibrary, receiver_from_recording
from radiokit.server.scan import Scanning, ScanService
from radiokit.server.scanplan import SCAN_RATE, ScanBand, ScanPlan, Sweep
from radiokit.server.sensors import SensorService
from radiokit.server.ships import ShipService
from radiokit.server.spectrum import RowMaker
from radiokit.server.sstv import SstvService, StreamOrigin
from radiokit.server.tracking import Tracked, Tracker, Tracking
from radiokit.server.workers import BlockWorker, IqBlock
from radiokit.sources.base import SampleSource, TunableSource
from radiokit.sources.file import FileSource
from radiokit.sources.rtlsdr import RtlSdrSource

__all__ = [
    "PASS_BYTES_PER_S",
    "PASS_RATE",
    "Engine",
    "EngineError",
    "EngineListener",
    "PassStatus",
    "PassTarget",
]

log = logging.getLogger(__name__)

_STATS_INTERVAL_S = 0.5
#: Commands waiting for the engine; more than this means it is stuck.
_MAX_COMMANDS = 64
#: Spectrum backlog before old blocks are skipped (~0.45 s at 14 ms per block).
_SPECTRUM_QUEUE = 32
#: Audio backlog before blocks are skipped (~0.9 s). Skipped blocks are audible gaps.
_AUDIO_QUEUE = 64
_METER_INTERVAL_S = 0.1
#: How long closing waits for a slow disk to complete the recording.
_FINISH_TIMEOUT_S = 30.0


class EngineListener(Protocol):
    """Receives engine output. Called from engine threads; must return quickly."""

    def on_row(self, seq: int, frame: bytes) -> None: ...

    def on_audio(self, seconds: float, frame: bytes) -> None: ...

    def on_meter(self, meter: dict[str, Any]) -> None: ...

    def on_state(self, state: dict[str, Any]) -> None: ...

    def on_stats(self, stats: dict[str, Any]) -> None: ...


class EngineError(Exception):
    """A failure to show to the user, with a stable ``code`` for the browser."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _closing() -> EngineError:
    return EngineError("closing", "the server is shutting down")


def _explain_open_failure(exc: Exception) -> EngineError:
    """Map what opening a dongle can raise to a code the browser has advice for."""
    if isinstance(exc, LibrtlsdrUnavailableError):
        return EngineError("no_driver", str(exc))
    errno = getattr(exc.__cause__, "errno", None)  # libusb code, see device.open_rtlsdr
    code = {-3: "no_permission", -6: "device_busy", -4: "device_lost"}.get(errno or 0)
    if code is None:
        code = "no_device" if "no RTL-SDR found" in str(exc) else "open_failed"
    return EngineError(code, str(exc))


#: Source, receiver and whether the radio was running.
_Before = tuple[SourceConfig, ReceiverSettings, bool]


_TaskKind = Literal[Tracked, "scanning", "echoes"]


@dataclass
class _Task:
    """Something other than listening that the radio was asked to do, until told to stop.

    Attributes:
        kind: What it is.
        before: What to go back to. Going directly from one task to another keeps it.
        plan: What to scan.
        hunt: Where to listen for balloons. It changes its mind, and asks to be tuned there.
        center: Where the radio was tuned for it.
    """

    kind: _TaskKind
    before: _Before
    plan: ScanPlan | None = None
    hunt: Hunt | None = None
    center: float = 0.0


#: Of the receiver from the center while tracking balloons. Nothing can be heard there, either.
_BALLOON_RECEIVER_HZ = 100e3

#: How the radio is set to track something at a fixed frequency: that frequency, the sample rate,
#: the gain and what to listen to.
#: There is nothing to hear, but without a receiver on this frequency the old one would stay, and
#: the hardware would be moved to where that is.
_TRACKING: dict[Tracked, tuple[float, float, float, ReceiverSettings]] = {
    "aircraft": (ADSB_HZ, ADSB_RATE, ADSB_GAIN_DB, ReceiverSettings(freq=ADSB_HZ, mode="am")),
    "ships": (
        AIS_HZ,
        AIS_RATE,
        AIS_GAIN_DB,
        ReceiverSettings(freq=AIS_CHANNELS["A"], mode="nbfm", bandwidth_hz=16e3),
    ),
}


#: How passes are recorded: enough band for any of the signals, away from the DC spike.
PASS_RATE = 1.024e6
#: Samples from a dongle have 8 bits each for I and Q.
PASS_BYTES_PER_S = 2 * PASS_RATE
#: Doppler shift of a low satellite at the horizon, as a part of the frequency.
MAX_DOPPLER = 2.5e-5
#: Wider signals are data, and sound like noise.
_WIDEST_VOICE_HZ = 50e3
#: Resolution for measuring how far a signal is above the noise: 1 kHz.
_SNR_NFFT = 1024
#: Less than this says nothing.
_NO_SIGNAL_DB = -10.0
#: Weight of the newest of ten measurements per second.
_SNR_SMOOTHING = 0.1

PassStatus = Literal["recording", "stopped", "released"]


@dataclass(frozen=True)
class PassTarget:
    """What to receive during a pass.

    Attributes:
        freq, bandwidth_hz: The signal, without Doppler shift.
        label: Begins the names of the files.
        details: Stored with the recording. Must not tell where the user is.
    """

    freq: float
    bandwidth_hz: float = 20e3
    label: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def receiver(self) -> ReceiverSettings:
        """For the level meter and, if it is something to be heard, for listening."""
        if self.bandwidth_hz > _WIDEST_VOICE_HZ:
            return ReceiverSettings(freq=self.freq, mode="wbfm", bandwidth_hz=self.bandwidth_hz)
        return ReceiverSettings(freq=self.freq, mode="nbfm", bandwidth_hz=self.bandwidth_hz)


@dataclass(frozen=True)
class _PassTask:
    """A pass that has the radio."""

    recording: Recording | None
    #: The radio as it was set for the pass.
    config: SourceConfig
    target: PassTarget
    #: What to go back to.
    before: _Before


class Engine:
    """Runs a source and its workers.

    Args:
        listener: Where rows, state changes and statistics go.
        source_factory: Builds a source from its configuration (a hook for tests).
        config: Source settings to offer initially; nothing is opened until :meth:`start`.
        receiver: Initial receiver settings.
        library: The recordings folder.
        sstv: Decodes pictures from the same blocks, if given.
        aircraft: Decodes ADS-B from the same blocks, if given.
        ships: Decodes AIS from the same blocks, if given.
        balloons: Decodes weather balloons from the same blocks, if given.
        sensors: Decodes wireless sensors from the same blocks, if given.
        packets: Decodes packet radio from the same blocks, if given.
        echoes: Looks for echoes of meteors while the radio listens for them, if given.
        rds: Receives the name and texts of the FM station from the same blocks, if given.
        scanner: Gets the blocks instead of all others while scanning, if given.
    """

    def __init__(
        self,
        listener: EngineListener,
        source_factory: Callable[[SourceConfig], SampleSource] = build_source,
        config: SourceConfig | None = None,
        receiver: ReceiverSettings | None = None,
        library: RecordingLibrary | None = None,
        sstv: SstvService | None = None,
        aircraft: AircraftService | None = None,
        scanner: ScanService | None = None,
        ships: ShipService | None = None,
        packets: PacketService | None = None,
        echoes: EchoService | None = None,
        balloons: BalloonService | None = None,
        sensors: SensorService | None = None,
        rds: RdsService | None = None,
    ) -> None:
        self._listener = listener
        self.library = library or RecordingLibrary("recordings")
        self.sstv = sstv
        self.packets = packets
        self.rds = rds
        self._readers: list[SstvService | PacketService] = [
            service for service in (sstv, packets) if service is not None
        ]
        self._trackers: dict[Tracked, Tracker[Any, Any]] = {
            service.kind: service
            for service in (aircraft, ships, balloons, sensors)
            if service is not None
        }
        self.sensors = sensors
        self.balloons = balloons
        if balloons is not None:
            balloons.tune = lambda hunt, center: self._submit(
                lambda: self._tune_for_balloons(hunt, center)
            )
        self.scanner = scanner
        self.echoes = echoes
        self._factory = source_factory
        self._commands: queue.Queue[tuple[Callable[[], None], Future[None]]] = queue.Queue(
            _MAX_COMMANDS
        )
        self._closing = False
        self._ended = False  # no command is carried out any more
        self._completed: deque[Recording] = deque()  # recordings whose files are complete
        self._thread = threading.Thread(target=self._run, name="radiokit-engine", daemon=True)

        # Everything below is only touched by the engine thread.
        self._config = config or SourceConfig(kind="simulated", center_freq=100.35e6)
        self._bias_tee = False  # wanted state; only ever set by an explicit, confirmed command
        self._source: SampleSource | None = None
        self._stream: Generator[ComplexArray, None, None] | None = None
        self._error: EngineError | None = None
        self._epoch = 0
        self._started_at = 0.0
        self._start_index = 0  # stream position at that time
        self._next_stats = 0.0
        self._row_marks: deque[tuple[float, int]] = deque(maxlen=6)

        self._rows = RowMaker(SpectrumSettings())
        self._spectrum = BlockWorker("spectrum", self._make_rows, _SPECTRUM_QUEUE)
        self._receiver = Receiver(receiver or ReceiverSettings(freq=100.1e6))
        self._audio = BlockWorker("audio", self._make_audio, _AUDIO_QUEUE)
        self._audio_seq = 0  # this and the next are only touched by the audio thread
        self._metered: list[AudioChunk] = []

        self._recording: Recording | None = None  # (the audio thread reads it)
        self._finishing: list[Recording] = []  # stopped, but still writing to disk
        self._recording_problem: dict[str, Any] | None = None
        self._recordings_rev = 0  # tells browsers when to fetch the list again
        self._pass: _PassTask | None = None  # (other threads read it)
        self._snr_db: float | None = None  # only touched by the audio thread
        # Tracking aircraft, ships or balloons, scanning, or listening for sensors or meteors, also
        # while a pass interrupts it.
        self._task: _Task | None = None
        # Where to tune next. Only set while the radio is really scanning; then the blocks go to
        # the scanner and to nobody else.
        self._sweep: Sweep | None = None
        # What to go back to after playing a recording.
        self._live = (self._config, self._receiver.settings)

    # -- lifecycle (any thread) ----------------------------------------------------------------
    def launch(self) -> None:
        """Start the engine's threads (idle until :meth:`start`)."""
        self._spectrum.start()
        self._audio.start()
        for reader in self._readers:
            reader.launch()
        for tracker in self._trackers.values():
            tracker.launch()
        if self.scanner is not None:
            self.scanner.launch()
        if self.echoes is not None:
            self.echoes.launch()
        if self.rds is not None:
            self.rds.launch()
        self._thread.start()

    def close(self, timeout: float = 8.0) -> None:
        """Close the source, complete any recording and end all threads. Safe to call twice."""
        self._closing = True
        if self._thread.is_alive():
            self._wake()
            self._thread.join(timeout)
            if self._thread.is_alive():
                log.warning("engine did not stop within %g s", timeout)
        self._end_recording()
        for recording in self._finishing:
            if not recording.join(_FINISH_TIMEOUT_S):
                log.error("the disk did not respond; a recording may be incomplete")
        self._audio.stop()
        self._spectrum.stop()
        for reader in self._readers:
            reader.close()
        for tracker in self._trackers.values():
            tracker.close()
        if self.scanner is not None:
            self.scanner.close()
        if self.echoes is not None:
            self.echoes.close()
        if self.rds is not None:
            self.rds.close()

    def _wake(self) -> None:
        """Have an idle engine look at what has changed. With a full queue it isn't idle."""
        with contextlib.suppress(queue.Full):
            self._commands.put_nowait((lambda: None, Future()))

    # -- commands (any thread) -----------------------------------------------------------------
    def _submit(self, fn: Callable[[], None]) -> Future[None]:
        done: Future[None] = Future()
        if self._closing:
            done.set_exception(_closing())
            return done
        try:
            self._commands.put_nowait((fn, done))
        except queue.Full:
            done.set_exception(EngineError("busy", "the radio is not responding"))
        if self._ended:  # just now, so the engine may not have seen this one
            self._refuse_commands()
        return done

    def _refuse_commands(self) -> None:
        """Answer the commands that nobody is going to carry out."""
        with contextlib.suppress(queue.Empty):
            while True:
                _, done = self._commands.get_nowait()
                if done.set_running_or_notify_cancel():
                    done.set_exception(_closing())

    def start(self, config: SourceConfig, receiver: ReceiverSettings | None = None) -> Future[None]:
        """Open ``config`` (replacing the current source). Fails with :class:`EngineError`.

        If the channel to listen to isn't inside the band, the hardware is tuned elsewhere.
        """
        return self._submit(lambda: self._start(config, receiver))

    def stop(self) -> Future[None]:
        """Close the source."""
        return self._submit(self._stop)

    def set_receiver(self, settings: ReceiverSettings) -> Future[None]:
        """Change what is received. The hardware only moves if the channel is out of band."""
        return self._submit(lambda: self._set_receiver(settings))

    def set_center(self, center_freq: float) -> Future[None]:
        """Move the hardware center frequency (while stopped: the one to start at).

        The receiver stays on its frequency if that is still captured; otherwise it moves along.
        """
        return self._submit(lambda: self._set_center(center_freq))

    def set_gain(self, gain: float | Literal["auto"]) -> Future[None]:
        """Set the tuner gain; a number is snapped to the nearest valid step."""
        return self._submit(lambda: self._set_gain(gain))

    def set_ppm(self, ppm: int) -> Future[None]:
        """Set the frequency correction (while stopped: the one to start with)."""
        return self._submit(lambda: self._set_ppm(ppm))

    def set_bias_tee(self, on: bool, confirmed: bool = False) -> Future[None]:
        """Switch 4.5 V on the antenna port. Switching it on needs ``confirmed=True``."""
        return self._submit(lambda: self._set_bias_tee(on, confirmed))

    def set_spectrum(self, settings: SpectrumSettings) -> Future[None]:
        """Change FFT size and row rate."""
        return self._submit(lambda: self._set_spectrum(settings))

    def start_recording(self, *, iq: bool, audio: bool) -> Future[None]:
        """Record what is being received. While recording IQ, the hardware settings are locked.

        Problems with the disk show up in the state, not here.
        """
        return self._submit(lambda: self._start_recording(iq, audio))

    def stop_recording(self) -> Future[None]:
        """End the recording. Its files are completed in the background."""
        return self._submit(self._stop_recording)

    def begin_pass(self, target: PassTarget) -> Future[None]:
        """Tune to ``target`` and record IQ until :meth:`end_pass`.

        Uses the radio that is running, or else the dongle. Never interrupts another recording,
        or the playback of one.
        """
        return self._submit(lambda: self._begin_pass(target))

    def end_pass(self) -> Future[None]:
        """End the recording of :meth:`begin_pass` and go back to what was received before."""
        return self._submit(self._end_pass)

    @property
    def pass_status(self) -> PassStatus | None:
        """What became of :meth:`begin_pass`, or ``None`` if no pass has the radio.

        ``stopped``: the recording has ended, but the radio is still where it was. ``released``: it
        was used for something else since, or it is gone, so :meth:`end_pass` leaves it alone.
        """
        task = self._pass
        if task is None:
            return None
        if task.recording is not None and task.recording is self._recording:
            return "recording"
        in_place = self._stream is not None and self._config == task.config
        return "stopped" if in_place and self._recording is None else "released"

    def start_tracking(self, what: Tracked = "aircraft", freq: float | None = None) -> Future[None]:
        """Tune to 1090 MHz for aircraft or 162 MHz for ships, until :meth:`stop_tracking`.

        For balloons, search their band, or listen at ``freq``. Repeating it searches again.

        Uses the source that is chosen. Refused during a recording, or the playback of one.
        """
        if what == "balloons":
            return self._submit(lambda: self._start_balloons(freq))
        if what == "sensors":
            return self.start_sensors(SENSOR_BANDS["433"])
        return self._submit(lambda: self._start_tracking(what))

    def start_sensors(self, band: Band) -> Future[None]:
        """Listen for sensors in ``band``, until :meth:`stop_tracking`. Refused as tracking is."""
        return self._submit(lambda: self._start_sensors(band))

    def stop_tracking(self, what: Tracked = "aircraft") -> Future[None]:
        """Go back to what was received before :meth:`start_tracking`."""
        return self._submit(lambda: self._stop_task(what))

    def start_scanning(self, band: ScanBand, threshold_db: float) -> Future[None]:
        """Sweep ``band`` until :meth:`stop_scanning`; a radio that already does so goes on.

        Uses the source that is chosen. Refused during a recording, or the playback of one.
        """
        return self._submit(lambda: self._start_scanning(band, threshold_db))

    def stop_scanning(self) -> Future[None]:
        """Go back to what was received before :meth:`start_scanning`."""
        return self._submit(lambda: self._stop_task("scanning"))

    def start_echoes(self, target: Transmitter) -> Future[None]:
        """Listen for echoes of ``target`` from meteors, until :meth:`stop_echoes`.

        Uses the source that is chosen. Refused during a recording, or the playback of one.
        """
        return self._submit(lambda: self._start_echoes(target))

    def stop_echoes(self) -> Future[None]:
        """Go back to what was received before :meth:`start_echoes`."""
        return self._submit(lambda: self._stop_task("echoes"))

    def listen_to(self, settings: ReceiverSettings) -> Future[None]:
        """Receive this, whatever the radio is doing now, and start it if it is stopped."""
        return self._submit(lambda: self._listen_to(settings))

    @property
    def receiving(self) -> SourceKind | None:
        """What kind of source is running."""
        return self._config.kind if self._stream is not None else None

    def set_playback(
        self, paused: bool | None = None, position_s: float | None = None
    ) -> Future[None]:
        """Pause, resume or move within the recording being played."""
        return self._submit(lambda: self._set_playback(paused, position_s))

    def check_deletable(self, recording_id: str) -> Future[None]:
        """Fail if the recording is open for playback."""
        return self._submit(lambda: self._check_deletable(recording_id))

    def recordings_changed(self) -> Future[None]:
        """Tell browsers that the recordings folder has changed."""
        return self._submit(self._recordings_changed)

    # -- engine thread -------------------------------------------------------------------------
    def _run(self) -> None:
        self._publish_state()
        try:
            while not self._closing:
                try:
                    self._run_commands()
                    if self._stream is not None:
                        self._pump(self._stream)
                except Exception as exc:  # a bug: the radio stops, but can be started again
                    log.exception("the engine failed")
                    self._stop_after(exc)
        finally:
            self._end_recording()
            self._release()
            self._ended = True
            self._refuse_commands()

    def _run_commands(self) -> None:
        """Run queued commands; when idle, wait for one."""
        while not self._closing:
            while self._completed:
                self._recording_done(self._completed.popleft())
            try:
                fn, done = self._commands.get(block=self._stream is None)
            except queue.Empty:
                return
            if not done.set_running_or_notify_cancel():
                continue
            try:
                fn()
            except Exception as exc:
                if not isinstance(exc, EngineError):
                    log.exception("command failed")
                done.set_exception(exc)
            else:
                done.set_result(None)

    def _pump(self, stream: Generator[ComplexArray, None, None]) -> None:
        """Move one block from the source to the workers."""
        source = self._source
        assert source is not None
        try:
            samples = next(stream)
        except StopIteration:
            if isinstance(source, FileSource):
                self._stream = None  # paused at the end
                self._end_recording()
                self._announce_end()
                self._publish_state()
                return
            # A dongle whose USB read ends without an error was unplugged; live sources never
            # just finish.
            self._fail(EngineError("device_lost", "the radio stopped sending samples"))
            return
        except Exception as exc:
            log.warning("source failed: %s", exc)
            self._fail(EngineError("device_lost", str(exc)))
            return
        samples.flags.writeable = False  # shared between workers
        stats = source.stats
        block = IqBlock(
            samples=samples,
            sample_index=stats.samples_delivered - samples.size + stats.dropped_samples,
            center_freq=source.block_center_freq,
            sample_rate=source.sample_rate,
            epoch=self._epoch,
        )
        if self._sweep is not None:
            self._scan(self._sweep, block)
        else:
            self._distribute(block)
        now = time.monotonic()
        if now >= self._next_stats and self._source is source:
            self._next_stats = now + _STATS_INTERVAL_S
            self._publish_stats(source, now)

    def _distribute(self, block: IqBlock) -> None:
        if self._recording is not None:
            self._recording.offer_iq(block)
        self._audio.offer(block)
        for reader in self._readers:
            reader.offer(block)
        for tracker in self._trackers.values():
            tracker.offer(block)
        if self.echoes is not None and self._doing("echoes"):
            self.echoes.offer(block)
        if self.rds is not None:
            self.rds.offer(block)
        self._spectrum.offer(block)

    def _scan(self, sweep: Sweep, block: IqBlock) -> None:
        """Hand a block to the scanner and, after the last one of a look, tune to the next slice."""
        self._audio.offer(replace(block, muted=True))  # listeners hear silence, not dropouts
        center = sweep.center
        look = sweep.take(block)
        if look is not None and self.scanner is not None:
            self.scanner.offer(look)
        if sweep.center == center:
            return

        def hop(source: SampleSource) -> None:
            assert isinstance(source, TunableSource)
            source.tune(sweep.center)

        try:
            self._adjust(hop)
        except EngineError as exc:
            if self._task is None:
                return  # the dongle is gone, which has been reported
            where = f"The radio refused {sweep.center / 1e6:.3f} MHz, so scanning ended."
            log.warning("scanning ended: %s", exc)
            if self.scanner is not None:
                self.scanner.report(where)
            with contextlib.suppress(EngineError):  # likewise
                self._stop_task("scanning")

    def _check_unlocked(self, what: str) -> None:
        if self._recording is not None and self._recording.iq:
            raise EngineError(
                "locked", f"{what} is locked while recording IQ. Stop the recording to change it."
            )

    def _start(self, config: SourceConfig, receiver: ReceiverSettings | None) -> None:
        self._check_unlocked("The radio")
        if config.kind == "recording" or self._sweep is not None:
            self._abandon_task()  # "Back to the dongle" then leads to what was there before
        elif config.kind != self._config.kind:
            self._task = None
        else:
            self._check_task(config)
        self._open(config, receiver)

    def _find_recording(
        self, config: SourceConfig, receiver: ReceiverSettings | None
    ) -> tuple[SourceConfig, ReceiverSettings]:
        """Complete the settings for playing a recording."""
        assert config.recording is not None
        try:
            info = self.library.info(config.recording)
            center, rate = info.center_freq, info.sample_rate
            if receiver is None and config.recording == self._config.recording:
                receiver = self._receiver.settings
            if receiver is None or not channel_fits(
                receiver.freq, receiver.bandwidth, center, rate
            ):
                receiver = receiver_from_recording(info)
            config = SourceConfig(
                kind="recording", recording=config.recording, center_freq=center, sample_rate=rate
            )
        except (OSError, ValueError) as exc:
            raise EngineError("unplayable", f"This recording can't be played: {exc}") from exc
        return config, receiver

    def _open(self, config: SourceConfig, receiver: ReceiverSettings | None = None) -> None:
        old = self._config
        if config.kind == "recording":
            config, receiver = self._find_recording(config, receiver)
            if old.kind != "recording":
                self._live = (old, self._receiver.settings)
        elif old.kind == "recording" and receiver is None:
            receiver = self._live[1]
        same_dongle = config.kind == "rtlsdr" and (old.kind, old.device_index) == (
            config.kind,
            config.device_index,
        )
        bias_tee = self._bias_tee and same_dongle and self._source is not None
        if self._recording is not None and (
            self._recording.iq or (config.kind, config.recording) != (old.kind, old.recording)
        ):
            # An audio recording simply goes on when, say, the sample rate changes.
            self._end_recording("The source changed, so the recording ended. It was saved.")
        self._release()
        self._bias_tee = False
        wanted = receiver or self._receiver.settings
        # (While scanning, the receiver waits on its frequency; the hardware goes its own way.)
        if self._sweep is None and not channel_fits(
            wanted.freq, wanted.bandwidth, config.center_freq, config.sample_rate
        ):
            center = place_center(wanted.freq, wanted.bandwidth, config.sample_rate)
            self._check_center(config, center)
            config = config.model_copy(update={"center_freq": center})
        self._receiver.settings = wanted
        self._config = config
        self._error = None
        source: SampleSource
        if config.recording is not None:
            source = FileSource(self.library.files(config.recording)["meta"], realtime=True)
        else:
            source = self._factory(config)
        source.stats.max_drop_events = 16
        try:
            source.open()
            if bias_tee and isinstance(source, RtlSdrSource):
                source.set_bias_tee(True)  # restarted, e.g. for a new rate: keep the LNA powered
                self._bias_tee = True
        except Exception as exc:
            source.close()
            error = _explain_open_failure(exc)
            log.warning("could not open %s: %s", config.kind, exc)
            self._fail(error)
            raise error from exc
        self._source = source
        self._announce_origin(source)
        self._begin_stream(source)
        self._publish_state()

    @property
    def _block_size(self) -> int:
        rate = self._config.sample_rate
        if self._config.kind == "recording":
            return round(rate * BLOCK_S)
        return block_size_for(rate)

    def _announce_origin(self, source: SampleSource) -> None:
        """Tell the decoders that an unrelated stream begins, and when it was received."""
        if self.sensors is not None:
            self.sensors.playing = self._config.kind == "recording"
        for tracker in self._trackers.values():
            receives = tracker.receives(source.center_freq, source.sample_rate)
            tracker.begin(self._config.kind, receives)
        if self.echoes is not None:
            self.echoes.begin(self._config.kind)
        if self.rds is not None:
            self.rds.begin()
        name: str = self._config.kind
        started = None
        if isinstance(source, FileSource) and self._config.recording is not None:
            name = self._config.recording
            started = self.library.started(name) + dt.timedelta(seconds=source.position_s)
        index = source.stats.samples_delivered + source.stats.dropped_samples
        for reader in self._readers:
            reader.begin(StreamOrigin(name, index, started))

    def _announce_end(self) -> None:
        """Tell the decoders that nothing more follows."""
        for reader in self._readers:
            reader.end()
        for tracker in self._trackers.values():
            tracker.end()
        if self.echoes is not None:
            self.echoes.end()

    def _begin_stream(self, source: SampleSource) -> None:
        self._stream = source.stream(self._block_size)
        self._epoch += 1
        self._started_at = time.monotonic()
        self._start_index = source.stats.samples_delivered + source.stats.dropped_samples
        self._next_stats = self._started_at + _STATS_INTERVAL_S
        self._row_marks.clear()

    def _stop(self) -> None:
        self._end_recording()
        self._release()
        self._bias_tee = False
        self._error = None
        self._abandon_task()
        self._publish_state()

    @staticmethod
    def _check_center(config: SourceConfig, center_freq: float) -> None:
        try:
            check_center_freq(config.kind, center_freq, config.direct_sampling)
        except ValueError as exc:
            raise EngineError("invalid", str(exc)) from exc

    def _adjust(self, change: Callable[[SampleSource], None]) -> None:
        """Change something on the open source.

        After a refusal it isn't certain what the dongle is set to, so it is reopened with the
        settings that worked.
        """
        if self._source is None:
            return
        try:
            change(self._source)
        except EngineError:
            raise
        except Exception as exc:
            log.warning("the radio refused a setting: %s", exc)
            self._open(self._config)  # raises, and reports, if the dongle is really gone
            raise EngineError("rejected", f"The radio refused that setting: {exc}") from exc

    def _move_hardware(self, center_freq: float) -> None:
        if self._config.kind == "recording":
            raise EngineError("invalid", "That is outside the band of this recording.")
        self._check_unlocked("The center frequency")
        self._check_center(self._config, center_freq)

        def move(source: SampleSource) -> None:
            if not isinstance(source, TunableSource):
                raise EngineError("invalid", "this source has a fixed frequency")
            source.tune(center_freq)

        self._adjust(move)
        self._config = self._config.model_copy(update={"center_freq": center_freq})
        self._check_task(self._config)

    def _set_receiver(self, settings: ReceiverSettings) -> None:
        self._leave_scan()
        config = self._config
        freq, bandwidth, rate = settings.freq, settings.bandwidth, config.sample_rate
        if not channel_fits(freq, bandwidth, config.center_freq, rate):
            if self._recording is not None and self._recording.iq:
                raise EngineError(
                    "locked",
                    "That is outside the band being recorded. Stop the recording to tune there.",
                )
            self._move_hardware(place_center(freq, bandwidth, rate))
        self._receiver.settings = settings
        self._publish_state()

    def _listen_to(self, settings: ReceiverSettings) -> None:
        self._check_unlocked("The radio")
        as_it_is = self._source is not None and self._task is None
        self._abandon_task()
        if self._config.kind == "recording":
            config, as_it_is = self._live[0], False
        else:
            config = self._config
        freq, width, rate = settings.freq, settings.bandwidth, config.sample_rate
        clear = abs(freq - config.center_freq) > width / 2  # of the DC spike
        if not (clear and channel_fits(freq, width, config.center_freq, rate)):
            config = config.model_copy(update={"center_freq": place_center(freq, width, rate)})
        if config.direct_sampling:
            config, as_it_is = config.model_copy(update={"direct_sampling": 0}), False
        if as_it_is:
            if config != self._config:
                self._move_hardware(config.center_freq)
            self._receiver.settings = settings
            self._publish_state()
        else:
            self._open(config, settings)

    def _set_center(self, center_freq: float) -> None:
        self._leave_scan()
        config, settings = self._config, self._receiver.settings
        self._move_hardware(center_freq)
        if not channel_fits(settings.freq, settings.bandwidth, center_freq, config.sample_rate):
            freq = center_freq + settings.freq - config.center_freq
            freq = min(max(freq, 0.0), TUNER_FREQ_RANGE[1])
            self._receiver.settings = settings.model_copy(update={"freq": freq})
        self._publish_state()

    def _tuner(self) -> RtlSdrSource:
        if not isinstance(self._source, RtlSdrSource):
            raise EngineError("invalid", "only a running dongle has this control")
        return self._source

    def _set_gain(self, gain: float | Literal["auto"]) -> None:
        tuner = self._tuner()
        self._check_unlocked("Gain")
        if gain != "auto" and tuner.valid_gains_db:
            gain = min(tuner.valid_gains_db, key=lambda g: abs(g - float(gain)))
        self._adjust(lambda _: tuner.set_gain(gain))
        self._config = self._config.model_copy(update={"gain": gain})
        self._publish_state()

    def _set_ppm(self, ppm: int) -> None:
        if self._config.kind != "rtlsdr":
            raise EngineError("invalid", "only a dongle has this control")
        self._check_unlocked("Correction")
        if self._source is not None:
            tuner = self._tuner()
            self._adjust(lambda _: tuner.set_ppm(ppm))
        self._config = self._config.model_copy(update={"ppm": ppm})
        if self._task is not None:  # it is a property of the dongle, so it stays afterwards
            config, receiver, running = self._task.before
            self._task.before = (config.model_copy(update={"ppm": ppm}), receiver, running)
        if self.echoes is not None:
            self.echoes.recalibrate()
        self._publish_state()

    def _set_bias_tee(self, on: bool, confirmed: bool) -> None:
        tuner = self._tuner()
        if on and not confirmed:
            raise EngineError("unconfirmed", "switching the bias tee on must be confirmed")
        self._adjust(lambda _: tuner.set_bias_tee(on))
        self._bias_tee = on
        self._publish_state()

    def _set_spectrum(self, settings: SpectrumSettings) -> None:
        self._rows.settings = settings
        self._row_marks.clear()
        self._publish_state()

    def _start_recording(self, iq: bool, audio: bool, target: PassTarget | None = None) -> None:
        source = self._source
        if self._recording is not None:
            raise EngineError("invalid", "A recording is already running.")
        if self._sweep is not None:
            raise EngineError("invalid", "The radio is scanning. Stop scanning to record.")
        hunt = self._task.hunt if self._task is not None and target is None else None
        if iq and hunt is not None and hunt.phase == "searching":
            raise EngineError(
                "invalid",
                "The radio is searching for balloons, and would have to stand still for this. "
                "Wait until it has found one, or type in its frequency.",
            )
        if source is None or self._stream is None:
            raise EngineError("invalid", "Start the radio before recording.")
        if iq and self._config.kind == "recording":
            raise EngineError(
                "invalid", "This IQ is already a recording. You can record its audio."
            )
        self._recording_problem = None
        self._recording = Recording(
            self.library,
            source.info(),
            self._receiver.settings,
            self._block_size / source.sample_rate,
            iq=iq,
            audio=audio,
            on_done=self._report_done,
            label=target.label if target else None,
            details=target.details if target else None,
        )
        self._recording.start()
        self._publish_state()

    def _report_done(self, recording: Recording) -> None:  # any thread
        """The files of a recording are complete. This must arrive even if the queue is full."""
        self._completed.append(recording)
        self._wake()

    def _stop_recording(self) -> None:
        self._end_recording()
        self._publish_state()

    def _begin_pass(self, target: PassTarget) -> None:
        if self._recording is not None:
            raise EngineError("invalid", "Another recording is running.")
        if self._source is not None and self._config.kind == "recording":
            raise EngineError("invalid", "A recording is being played.")
        running = self._source is not None
        before = (self._config, self._receiver.settings, running)
        config = self._live[0] if self._config.kind == "recording" else self._config
        width = target.bandwidth_hz + 2 * MAX_DOPPLER * target.freq
        config = config.model_copy(
            update={
                "kind": config.kind if running else "rtlsdr",
                "recording": None,
                "sample_rate": PASS_RATE,
                "center_freq": place_center(target.freq, width, PASS_RATE),
                "direct_sampling": 0,
            }
        )
        self._sweep = None  # paused; the task stays
        try:
            self._open(config, target.receiver)
            self._start_recording(iq=True, audio=False, target=target)
        except EngineError:
            if self._error is None:
                self._restore(before)
            raise
        self._pass = _PassTask(self._recording, self._config, target, before)
        self._follow_station()

    def _end_pass(self) -> None:
        if self._pass is None:
            return
        task, self._pass = self._pass, None
        if task.recording is self._recording:
            self._end_recording()
        # Leave the radio alone if someone has used it for something else meanwhile.
        if self._source is not None and self._config == task.config and self._recording is None:
            self._restore(task.before)
        elif self._stream is None:
            if self._config == task.config:  # the radio is gone: put the old settings back
                self._config, self._receiver.settings, _ = task.before
            self._abandon_task()
        else:
            self._check_task(self._config)
        self._publish_state()

    def _receives(self, what: Tracked) -> bool:
        tracker = self._trackers.get(what)
        return (
            tracker is not None
            and self._stream is not None
            and tracker.receives(self._config.center_freq, self._config.sample_rate)
        )

    def _check_task(self, config: SourceConfig) -> None:
        """Tracking, or listening for meteors, has ended if ``config`` is something else."""
        if self._task is None:
            return
        if self._task.kind == "echoes":
            if not self._hears_echoes(config):
                self._task = None
                if self.echoes is not None:
                    self.echoes.report("Listening ended because the radio was tuned elsewhere.")
            return
        if self._task.kind == "balloons":
            if (config.center_freq, config.sample_rate) != (self._task.center, SCAN_RATE):
                self._task = None  # (they are still decoded, if any are in the new band)
            return
        tracker = None if self._task.kind == "scanning" else self._trackers.get(self._task.kind)
        if tracker is None or not tracker.receives(config.center_freq, config.sample_rate):
            self._task = None

    def _before(self) -> _Before:
        """What to go back to after a new task: what the radio did before the current one."""
        if self._task is not None:
            return self._task.before
        return self._config, self._receiver.settings, self._source is not None

    def _live_config(self, before: _Before) -> SourceConfig:
        """The radio that a task uses."""
        return self._live[0] if before[0].kind == "recording" else before[0]

    def _check_free(self, doing: str, to_do: str, start: str) -> None:
        """Fail if the radio must not be retuned for a task."""
        if self._recording is not None:
            message = f"A recording is running. Stop it first: {doing} retunes the radio."
            if self._pass is not None:
                message = f"A satellite pass is being recorded. {start} when it is over."
            raise EngineError("locked", message)
        if self._source is not None and self._config.kind == "recording":
            raise EngineError(
                "invalid", f"A recording is being played. Go back to the radio to {to_do}."
            )

    def _start_tracking(self, what: Tracked) -> None:
        if what not in self._trackers:
            raise EngineError("invalid", f"Tracking {what} is not available.")
        self._check_free(f"tracking {what}", f"track {what}", "Start tracking")
        if self._doing(what) or self._receives(what):
            return
        before = self._before()
        center, rate, gain, receiver = _TRACKING[what]
        config = self._live_config(before).model_copy(
            update={
                "center_freq": center,
                "sample_rate": rate,
                "gain": gain,
                "direct_sampling": 0,
            }
        )
        self._task, self._sweep = _Task(what, before), None
        self._open(config, receiver)

    def _start_balloons(self, freq: float | None) -> None:
        if self.balloons is None:
            raise EngineError("invalid", "Tracking balloons is not available.")
        self._check_free("tracking balloons", "track balloons", "Start tracking")
        hunt = Hunt(freq)
        self.balloons.follow(hunt)
        if self._task is not None and self._task.kind == "balloons" and self._stream is not None:
            # Search again, or elsewhere: the flights so far stay in the list.
            self._task.hunt = hunt
            self._tune_for_balloons(hunt, hunt.center)
            return
        before = self._before()
        config = self._live_config(before).model_copy(
            update={
                "center_freq": hunt.center,
                "sample_rate": SCAN_RATE,
                "gain": BALLOON_GAIN_DB,
                "direct_sampling": 0,
            }
        )
        self._task = _Task("balloons", before, hunt=hunt, center=hunt.center)
        self._sweep = None
        self._open(config, self._balloon_receiver(hunt.center))

    @staticmethod
    def _balloon_receiver(center: float) -> ReceiverSettings:
        """There is nothing to hear, but the receiver has to be somewhere in the band."""
        return ReceiverSettings(
            freq=center + _BALLOON_RECEIVER_HZ, mode="nbfm", bandwidth_hz=12.5e3
        )

    def _tune_for_balloons(self, hunt: Hunt, center: float) -> None:
        """What the balloon service asks for. It asks again if nothing comes of it."""
        task = self._task
        if (
            task is None
            or task.hunt is not hunt
            or self._stream is None
            or (self._config.center_freq, self._config.sample_rate) != (task.center, SCAN_RATE)
            or (self._recording is not None and self._recording.iq)
        ):
            return  # tracking has ended, a pass has the radio, or it must stay where it is

        def tune(source: SampleSource) -> None:
            assert isinstance(source, TunableSource)
            source.tune(center)

        try:
            self._adjust(tune)
        except EngineError as exc:
            if self._task is None:
                return  # the dongle is gone, which has been reported
            log.warning("tracking balloons ended: %s", exc)
            assert self.balloons is not None
            self.balloons.report(
                f"The radio refused {center / 1e6:.3f} MHz, so tracking balloons ended."
            )
            with contextlib.suppress(EngineError):  # likewise
                self._stop_task("balloons")
            return
        task.center = center
        self._config = self._config.model_copy(update={"center_freq": center})
        self._receiver.settings = self._balloon_receiver(center)
        self._publish_state()

    def _start_sensors(self, band: Band) -> None:
        sensors = self.sensors
        if sensors is None:
            raise EngineError("invalid", "Listening for sensors is not available.")
        if not sensors.look():
            raise EngineError(
                "invalid", f"This needs rtl_433. On Debian and Ubuntu: {INSTALL_HINT}"
            )
        self._check_free("listening for sensors", "listen for sensors", "Start listening")
        doing = self._doing("sensors")
        if doing and self._receives("sensors") and sensors.band == band and not sensors.gave_up:
            return
        before = self._before()
        config = self._live_config(before)
        self._check_center(config.model_copy(update={"direct_sampling": 0}), band.center)
        # (Going from one band to another keeps the gain that was set meanwhile.)
        config = config.model_copy(
            update={
                "center_freq": band.center,
                "sample_rate": SENSOR_RATE,
                "gain": self._config.gain if doing else SENSOR_GAIN_DB,
                "direct_sampling": 0,
            }
        )
        sensors.band = band
        self._task, self._sweep = _Task("sensors", before), None
        # There is nothing to hear, but the receiver has to be somewhere in the band.
        self._open(config, ReceiverSettings(freq=band.freq, mode="nbfm", bandwidth_hz=16e3))

    def _start_scanning(self, band: ScanBand, threshold_db: float) -> None:
        if self.scanner is None:
            raise EngineError("invalid", "Scanning is not available.")
        task = self._task
        if task is not None and task.plan is not None and task.plan.band == band:
            self.scanner.set_threshold(threshold_db)
            return
        self._check_free("scanning", "scan", "Start scanning")
        before = self._before()
        config = self._live_config(before)
        plan = self.scanner.begin(ScanPlan(band), config.kind)
        self.scanner.set_threshold(threshold_db)
        config = config.model_copy(
            update={
                "center_freq": plan.slices[0].center,
                "sample_rate": SCAN_RATE,
                "gain": band.shape.gain_db if config.gain == "auto" else config.gain,
                "direct_sampling": 0,
            }
        )
        self._task, self._sweep = _Task("scanning", before, plan), Sweep(plan)
        self._open(config, before[1])

    def _start_echoes(self, target: Transmitter) -> None:
        if self.echoes is None:
            raise EngineError("invalid", "Listening for meteors is not available.")
        self._check_free("listening for meteors", "listen for meteors", "Start listening")
        if self._doing("echoes") and self.echoes.target == target:
            return
        before = self._before()
        config = self._live_config(before)
        self._check_center(
            config.model_copy(update={"direct_sampling": 0}), listening_center(target.freq)
        )
        # (Going from one transmitter to another keeps the gain that was set meanwhile.)
        gain = self._config.gain if self._doing("echoes") else config.gain
        config = config.model_copy(
            update={
                "center_freq": listening_center(target.freq),
                "sample_rate": LISTEN_RATE,
                "gain": ECHO_GAIN_DB if gain == "auto" else gain,
                "direct_sampling": 0,
            }
        )
        self.echoes.aim(target)
        self._task, self._sweep = _Task("echoes", before), None
        self._open(config, listening_receiver(target))

    def _hears_echoes(self, config: SourceConfig) -> bool:
        return self.echoes is not None and self.echoes.receives(
            config.center_freq, config.sample_rate
        )

    def _echo_status(self) -> Listening:
        if not self._doing("echoes"):
            return "stopped"
        live = self._stream is not None and self._hears_echoes(self._config)
        return "live" if live else "paused"

    def _doing(self, kind: _TaskKind) -> bool:
        task = self._task  # (the audio thread asks, too)
        return task is not None and task.kind == kind

    def _stop_task(self, kind: _TaskKind) -> None:
        if self._task is None or self._task.kind != kind:
            return
        before = self._task.before
        if self._pass is not None:  # the pass goes on, and then the radio goes back
            self._pass = replace(self._pass, before=before)
            self._task = None
        else:
            self._check_unlocked("The radio")
            self._task = None
            self._restore(before)
        self._publish_state()

    def _abandon_task(self) -> None:
        """The radio stops or is wanted elsewhere: put the old settings back, without using them."""
        self._sweep = None
        if self._task is not None:
            (self._config, self._receiver.settings, _), self._task = self._task.before, None

    def _leave_scan(self) -> None:
        """The radio is wanted for something else: go back to where it was, and have it running."""
        if self._sweep is None or self._task is None:
            return
        before, self._task, self._sweep = self._task.before, None, None
        self._open(self._live_config(before), before[1])

    def _tracking_status(self, what: Tracked) -> Tracking:
        if self._receives(what):
            return "playback" if self._config.kind == "recording" else "live"
        return "paused" if self._doing(what) else "stopped"

    def _scanning_status(self) -> Scanning:
        if self._sweep is not None and self._stream is not None:
            return "scanning"
        return "paused" if self._doing("scanning") else "stopped"

    def _restore(self, before: _Before) -> None:
        config, receiver, running = before
        plan = self._task.plan if self._task is not None else None
        self._sweep = Sweep(plan) if plan is not None else None  # after a pass
        if running:
            self._open(config, receiver)
        else:
            self._stop()
            self._config, self._receiver.settings = config, receiver

    def _end_recording(self, problem: str | None = None) -> None:
        """Stop feeding the recording and let it complete its files. Doesn't wait."""
        recording, self._recording = self._recording, None
        if recording is not None:
            self._finishing.append(recording)
            recording.finish(problem)

    def _recording_done(self, recording: Recording) -> None:
        if recording is self._recording:  # it ended by itself
            self._recording = None
        else:
            self._finishing.remove(recording)
        if recording.problem:
            self._recordings_rev += 1  # (also makes this message distinct from the last one)
            self._recording_problem = {"id": self._recordings_rev, "message": recording.problem}
        self._recordings_changed()

    def _recordings_changed(self) -> None:
        self._recordings_rev += 1
        self._publish_state()

    def _check_deletable(self, recording_id: str) -> None:
        if self._source is not None and self._config.recording == recording_id:
            raise EngineError("in_use", "This recording is being played. Stop it first.")

    def _set_playback(self, paused: bool | None, position_s: float | None) -> None:
        source = self._source
        if not isinstance(source, FileSource):
            raise EngineError("invalid", "No recording is being played.")
        play = self._stream is not None if paused is None else not paused
        if position_s is not None:
            source.seek(position_s)
        elif play and self._stream is None and source.position_s >= source.recording.duration_s:
            source.seek(0)  # play again
        elif play == (self._stream is not None):
            return
        else:
            source.seek(source.position_s)
        if self._stream is not None:
            self._stream.close()
            self._stream = None
        if position_s is not None or source.position_s == 0:
            self._announce_origin(source)
        if play:
            self._begin_stream(source)
        self._publish_state()

    def _fail(self, error: EngineError) -> None:
        if self.echoes is not None and self._doing("echoes"):
            self.echoes.report(f"Listening ended because the radio stopped: {error.message}")
        self._end_recording("The radio stopped, so the recording ended. It was saved.")
        self._release()
        self._bias_tee = False
        self._error = error
        self._abandon_task()
        self._publish_state()

    def _stop_after(self, exc: Exception) -> None:
        """Stop the radio because of an error that nobody expected. Never raises."""
        try:
            self._fail(EngineError("internal", f"Something went wrong: {exc}"))
        except Exception:
            log.exception("the engine could not stop the radio properly")
            self._stream = None  # or the same would go on without end

    def _release(self) -> None:
        """Close stream and source. Never raises."""
        if self._source is not None:
            self._announce_end()
        stream, self._stream = self._stream, None
        source, self._source = self._source, None
        for closeable in (stream, source):
            if closeable is not None:
                try:
                    closeable.close()
                except Exception:
                    log.exception("error while closing the source")

    # -- output --------------------------------------------------------------------------------
    def _make_rows(self, block: IqBlock) -> None:  # spectrum thread
        for seq, frame in self._rows.process(block):
            self._listener.on_row(seq, frame)

    def _make_audio(self, block: IqBlock) -> None:  # audio thread
        chunk = self._receiver.silence(block) if block.muted else self._receiver.process(block)
        if any(
            self._doing(what) and tracker.receives(block.center_freq, block.sample_rate)
            for what, tracker in self._trackers.items()
        ):
            # Nobody chose to listen to this, and it is only noise.
            chunk = replace(chunk, samples=np.zeros_like(chunk.samples))
        if self._receives_data():
            chunk = replace(chunk, samples=np.zeros_like(chunk.samples))  # likewise
        if chunk.samples.size:
            recording = self._recording
            if recording is not None:
                recording.offer_audio(chunk.samples)
            frame = encode_audio(chunk.samples, self._audio_seq, block.epoch)
            self._audio_seq += 1
            self._listener.on_audio(chunk.samples.size / AUDIO_RATE, frame)
        self._metered.append(chunk)
        if sum(c.samples.size for c in self._metered) < _METER_INTERVAL_S * AUDIO_RATE:
            return
        levels = [c.level_db for c in self._metered if c.level_db is not None]
        mean = 10 * np.log10(np.mean([10 ** (db / 10) for db in levels])) if levels else None
        self._listener.on_meter(
            {
                "type": "meter",
                "level_db": None if mean is None else round(float(mean), 1),
                "squelched": chunk.squelched,
                "clipped": max(c.clipped for c in self._metered),
                "snr_db": self._measure_snr(block),
            }
        )
        self._metered.clear()

    def _receives_data(self) -> bool:
        """The receiver is on the signal of a pass that isn't sound, though it is set to WBFM."""
        task = self._pass
        return (
            task is not None
            and task.target.bandwidth_hz > _WIDEST_VOICE_HZ
            and self._receiver.settings == task.target.receiver
        )

    def _measure_snr(self, block: IqBlock) -> float | None:
        """How far the signal of a pass is above the noise. The recording gets the best value."""
        task = self._pass
        if task is None or task.config.center_freq != block.center_freq:
            self._snr_db = None
            return None
        target = task.target
        width = target.bandwidth_hz + 2 * MAX_DOPPLER * target.freq
        offset = target.freq - block.center_freq
        now = estimate_snr_db(block.samples, block.sample_rate, offset, width, _SNR_NFFT)
        now = max(now, _NO_SIGNAL_DB)
        before = now if self._snr_db is None else self._snr_db
        self._snr_db = before + _SNR_SMOOTHING * (now - before)
        if task.recording is not None:
            task.recording.note_snr(self._snr_db)
        return round(self._snr_db, 1)

    def _follow_station(self) -> None:
        """RDS is received from whatever is listened to, if that can be an FM station."""
        if self.rds is None:
            return
        listening = self._source is not None and self._sweep is None and not self._receives_data()
        self.rds.follow(self._receiver.settings if listening else None)

    def _publish_state(self) -> None:
        source, recording = self._source, self._recording
        for what, tracker in self._trackers.items():
            tracker.set_status(self._tracking_status(what), self._doing(what))
        if self.scanner is not None:
            self.scanner.set_status(self._scanning_status())
        if self.echoes is not None:
            self.echoes.set_status(self._echo_status())
        self._follow_station()
        # While scanning, the settings shown are those that the radio goes back to.
        config = self._config
        if self._sweep is not None and self._task is not None:
            config = self._task.before[0]
        self._listener.on_state(
            {
                "type": "state",
                "running": source is not None,
                "source": config.model_dump(),
                "scanning": self._sweep is not None,
                # The live source to return to after playing a recording.
                "live": (self._live[0] if config.kind == "recording" else config).model_dump(),
                "receiver": {
                    **self._receiver.settings.model_dump(),
                    "bandwidth_hz": self._receiver.settings.bandwidth,
                },
                "tuner": (
                    {
                        "name": source.tuner,
                        "gains_db": source.valid_gains_db,
                        "gain_db": source.actual_gain_db,
                        "gain_works": source.direct_sampling == 0,
                        "bias_tee": self._bias_tee,
                    }
                    if isinstance(source, RtlSdrSource)
                    else None
                ),
                "hardware": source.info().hardware if source is not None else None,
                "spectrum": self._rows.settings.model_dump(),
                "recording": (
                    {"iq": recording.iq, "audio": recording.audio} if recording else None
                ),
                "recording_problem": self._recording_problem,
                "recordings_rev": self._recordings_rev,
                "playback": (
                    {
                        "paused": self._stream is None,
                        "position_s": source.position_s,
                        "duration_s": source.recording.duration_s,
                    }
                    if isinstance(source, FileSource)
                    else None
                ),
                "error": (
                    {"code": self._error.code, "message": self._error.message}
                    if self._error
                    else None
                ),
            }
        )

    def _publish_stats(self, source: SampleSource, now: float) -> None:
        s = source.stats
        rows = self._rows.rows
        self._row_marks.append((now, rows))
        t0, n0 = self._row_marks[0]
        total = s.samples_delivered + s.dropped_samples - self._start_index
        self._listener.on_stats(
            {
                "type": "stats",
                "uptime_s": now - self._started_at,
                # Lost between the dongle and the engine: gone for every consumer.
                "dropped_samples": s.dropped_samples,
                # Skipped by the display only.
                "skipped_blocks": self._spectrum.skipped,
                "skipped_audio_blocks": self._audio.skipped,
                "rows_per_s": (rows - n0) / (now - t0) if now > t0 else None,
                # How far the stream trails real time. Grows if this machine can't keep up.
                "behind_s": max(0.0, now - self._started_at - total / source.sample_rate),
                "recording": self._recording.status() if self._recording else None,
                "position_s": source.position_s if isinstance(source, FileSource) else None,
            }
        )
