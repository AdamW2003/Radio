"""``radio``: command-line interface.

Commands that take live input (``record``, ``listen``, ``spectrum``, ``scan``, ``decode``,
``meteors`` and ``sensors``) accept ``--simulate`` to use a virtual radio instead of a dongle.
"""

import contextlib
import json
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer
from pydantic import ValidationError
from rich.markup import escape
from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table

from radiokit import __version__
from radiokit.cli.common import (
    console,
    default_output,
    duration_opt,
    fail,
    freq_opt,
    live_source,
    load_preset,
    open_source_or_fail,
    radio_settings,
    setup_logging,
)
from radiokit.units import format_duration, format_freq, parse_freq

if TYPE_CHECKING:
    from collections.abc import Sequence

    from radiokit.analysis import DetectedSignal
    from radiokit.decoders import Decoder, Detection
    from radiokit.demod.base import Demodulator
    from radiokit.dsp.types import FloatArray
    from radiokit.meteors.transmitters import Transmitter
    from radiokit.pipeline import DemodSink, PipelineResult
    from radiokit.sinks import Sink
    from radiokit.sources import SampleSource

app = typer.Typer(
    name="radio",
    help="RTL-SDR toolkit: record, play back, listen, analyze and decode.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)

# --- shared option types ----------------------------------------------------------------------
FreqOpt = Annotated[
    str | None, typer.Option("--freq", "-f", help="Center frequency, e.g. 100.1M, 1090MHz.")
]
RateOpt = Annotated[str | None, typer.Option("--rate", "-r", help="Sample rate, e.g. 2.4M.")]
GainOpt = Annotated[
    str | None, typer.Option("--gain", "-g", help="Tuner gain in dB, or 'auto' (AGC).")
]
PresetOpt = Annotated[
    str | None, typer.Option("--preset", "-p", help="Named preset (see `radio presets`).")
]
PpmOpt = Annotated[int | None, typer.Option("--ppm", help="Frequency correction (ppm).")]
BiasOpt = Annotated[
    bool | None,
    typer.Option(
        "--bias-tee/--no-bias-tee",
        help="Power an LNA/active antenna with 4.5 V. Off by default. See docs before using!",
    ),
]
DirectOpt = Annotated[
    int | None,
    typer.Option("--direct-sampling", help="0=off, 2=Q-branch (V3 HF, 0.5-28.8 MHz)."),
]
LoOffsetOpt = Annotated[
    str | None,
    typer.Option("--lo-offset", help="Offset tuning to avoid the DC spike, e.g. 250k."),
]
DeviceOpt = Annotated[int | None, typer.Option("--device", "-d", help="Device index.")]
SimOpt = Annotated[
    bool, typer.Option("--simulate", help="Use a virtual radio (no hardware needed).")
]


@app.callback()
def main(
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Debug logging.")] = False,
    version: Annotated[bool, typer.Option("--version", help="Show version and exit.")] = False,
) -> None:
    """RTL-SDR toolkit: record, play back, listen, analyze and decode."""
    if version:
        console.print(f"radiokit {__version__}")
        raise typer.Exit()
    setup_logging(verbose)


# --- devices / doctor / presets / info ----------------------------------------------------------
@app.command()
def devices(
    no_probe: Annotated[
        bool, typer.Option("--no-probe", help="Don't open devices to read tuner/gains.")
    ] = False,
) -> None:
    """List attached RTL-SDR dongles, their tuner type and valid gains."""
    from radiokit.device import LibrtlsdrUnavailableError, list_devices

    try:
        devs = list_devices(probe=not no_probe)
    except LibrtlsdrUnavailableError as exc:
        fail(str(exc))
    if not devs:
        fail("no RTL-SDR devices found (is it plugged in? try `radio doctor`)")
    table = Table(title="RTL-SDR devices")
    for col in ("#", "Name", "Manufacturer / Product", "Serial", "Tuner", "Valid gains (dB)"):
        table.add_column(col)
    for d in devs:
        gains = ", ".join(f"{g:g}" for g in d.gains_db) if d.gains_db else ""
        table.add_row(
            str(d.index),
            escape(d.name),
            escape(f"{d.manufacturer} / {d.product}"),
            escape(d.serial),
            d.tuner or f"[red]{escape(str(d.error))}[/]",
            gains,
        )
    console.print(table)


@app.command()
def doctor() -> None:
    """Check the Linux setup (library, kernel driver, udev rules, device, audio)."""
    from radiokit.device import diagnose

    table = Table(title="radiokit doctor")
    table.add_column("Check")
    table.add_column("")
    table.add_column("Detail", overflow="fold")
    worst = 0
    for c in diagnose():
        mark = {True: "[green]✓[/]", False: "[red]✗[/]", None: "[yellow]?[/]"}[c.ok]
        if c.ok is False:
            worst = 1
        table.add_row(c.name, mark, escape(c.detail))
    console.print(table)
    if worst:
        console.print("See docs/linux-setup.md for fixes.")
    raise typer.Exit(worst)


@app.command()
def presets() -> None:
    """List named presets (built-in and ~/.config/radiokit/presets.toml)."""
    from radiokit.config.presets import load_presets

    table = Table(title="Presets")
    table.add_column("Name", no_wrap=True, style="bold")
    for col in ("Frequency", "Rate", "Gain", "Demod", "Decoder"):
        table.add_column(col, no_wrap=True)
    table.add_column("Description", overflow="fold", min_width=24)
    try:
        all_presets = load_presets()
    except (ValueError, OSError) as exc:
        fail(str(exc))
    for name, p in sorted(all_presets.items()):
        r = p.radio
        table.add_row(
            escape(name),
            format_freq(r.center_freq),
            f"{r.sample_rate / 1e6:g} MS/s",
            str(r.gain),
            p.demod.mode if p.demod else "",
            escape(p.decoder or ""),
            escape(p.description),
        )
    console.print(table)


@app.command()
def info(
    recording: Annotated[Path, typer.Argument(help="SigMF .sigmf-meta/.sigmf-data or stem.")],
) -> None:
    """Print a summary of a recording's metadata."""
    from radiokit.sources.file import read_recording_info

    try:
        r = read_recording_info(recording)
    except (FileNotFoundError, ValueError) as exc:
        fail(str(exc))
    table = Table(show_header=False, title=escape(str(r.meta_path or r.data_path)))
    table.add_column("key", style="bold")
    table.add_column("value", overflow="fold")
    rows = [
        ("Center frequency", format_freq(r.center_freq)),
        ("Sample rate", f"{r.sample_rate / 1e6:g} MS/s"),
        ("Datatype", r.datatype),
        ("Samples", f"{r.num_samples:,}"),
        ("Duration", format_duration(r.duration_s)),
        ("Data size", f"{r.data_path.stat().st_size / 1e6:.2f} MB"),
        ("Start (UTC)", r.datetime or "-"),
        ("Hardware", r.hardware or "-"),
        ("Recorder", r.recorder or "-"),
        ("Description", r.description or "-"),
        ("Captures", str(len(r.captures))),
        ("Annotations", str(len(r.annotations))),
    ]
    rows += [
        (k.split(":", 1)[1], str(v)) for k, v in r.global_meta.items() if k.startswith("radiokit:")
    ]
    for k, v in rows:
        table.add_row(escape(k), escape(v))  # it can come from anywhere
    console.print(table)
    if r.annotations:
        at = Table(title="Annotations (first 20)")
        for col in ("start", "t (s)", "length", "label", "comment"):
            at.add_column(col, overflow="fold")
        for a in r.annotations[:20]:
            start = int(a.get("core:sample_start", 0))
            at.add_row(
                str(start),
                f"{start / r.sample_rate:.4f}",
                escape(str(a.get("core:sample_count", ""))),
                escape(str(a.get("core:label", ""))),
                escape(str(a.get("core:comment", ""))),
            )
        console.print(at)


# --- record ----------------------------------------------------------------------------------
@app.command()
def record(
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="Output path (stem). Default: recordings/")
    ] = None,
    freq: FreqOpt = None,
    rate: RateOpt = None,
    gain: GainOpt = None,
    duration: Annotated[
        str | None, typer.Option("--duration", "-t", help="e.g. 10s, 1m30s (default: Ctrl+C)")
    ] = None,
    fmt: Annotated[
        str, typer.Option("--format", help="cu8 (native, 2 B/sample) or cf32 (8 B/sample).")
    ] = "cu8",
    raw: Annotated[
        bool, typer.Option("--raw", help="Write a headerless .cu8/.cf32 instead of SigMF.")
    ] = False,
    preset: PresetOpt = None,
    ppm: PpmOpt = None,
    bias_tee: BiasOpt = None,
    direct_sampling: DirectOpt = None,
    lo_offset: LoOffsetOpt = None,
    device: DeviceOpt = None,
    description: Annotated[str, typer.Option(help="Free-text description (SigMF).")] = "",
    overwrite: Annotated[bool, typer.Option(help="Replace existing files.")] = False,
    simulate: SimOpt = False,
) -> None:
    """Record IQ to SigMF (or raw) without dropping samples. Stop with Ctrl+C or --duration."""
    from radiokit.pipeline import PipelineResult, run_pipeline
    from radiokit.sinks import RawRecorder, SigMFRecorder

    p = load_preset(preset)
    settings = radio_settings(
        p, freq=freq, rate=rate, gain=gain, ppm=ppm, bias_tee=bias_tee,
        direct_sampling=direct_sampling, lo_offset=lo_offset, device=device,
    )  # fmt: skip
    seconds = duration_opt(duration)
    if fmt not in ("cu8", "cf32", "cf32_le"):
        fail("--format must be cu8 or cf32")
    out = output or default_output(preset or f"{settings.center_freq / 1e6:g}MHz")
    if settings.bias_tee:
        console.print("[bold yellow]Bias tee ON:[/] 4.5 V on the antenna port.")

    source = live_source(settings, simulate, realtime=True)
    open_source_or_fail(source)
    try:
        src_info = source.info()
        rec: RawRecorder | SigMFRecorder
        if raw:
            rec = RawRecorder(out, datatype=fmt, overwrite=overwrite)
            paths = f"  data: {rec.path}"
        else:
            rec = SigMFRecorder.from_source_info(
                out, src_info, datatype=fmt, description=description, overwrite=overwrite
            )
            paths = f"  meta: {rec.meta_path}\n  data: {rec.data_path}"
        total = int(seconds * settings.sample_rate) if seconds else None
        console.print(
            f"Recording {format_freq(settings.center_freq)} @ {settings.sample_rate / 1e6:g} MS/s, "
            f"gain {src_info.gain_db if src_info.gain_db is not None else 'auto'}"
            f"{' (simulated)' if simulate else ''} → [bold]{escape(str(out))}[/]"
            + ("" if seconds else "  (Ctrl+C to stop)")
        )
        with Progress(
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TextColumn("{task.fields[secs]:.1f} s"),
            TextColumn("[red]{task.fields[drops]}"),
            TimeElapsedColumn(),
            console=console,
        ) as progress:
            task = progress.add_task("recording", total=total, secs=0.0, drops="")

            def update(res: PipelineResult) -> None:
                drops = f"dropped {res.dropped_samples:,}" if res.dropped_samples else ""
                progress.update(
                    task,
                    completed=res.samples,
                    secs=res.samples / settings.sample_rate,
                    drops=drops,
                )

            try:
                result = run_pipeline(source, [rec], num_samples=total, on_block=update)
            except FileExistsError as exc:
                fail(f"{exc}")
    finally:
        source.close()

    console.print(
        f"[green]Saved[/] {result.samples:,} samples "
        f"({format_duration(result.samples / settings.sample_rate)})"
        + (" [yellow](stopped early)[/]" if result.interrupted else "")
    )
    console.print(escape(paths))
    if result.dropped_samples:
        console.print(
            f"[bold red]Warning:[/] {result.dropped_samples:,} samples dropped in "
            f"{len(result.drop_events)} gap(s) (annotated in the metadata). Use a lower --rate "
            "or a faster disk."
        )
    else:
        console.print("  no samples dropped")


# --- play / listen -------------------------------------------------------------------------
DemodOpt = Annotated[str | None, typer.Option("--demod", "-m", help="wbfm, nbfm, am, usb or lsb.")]
OffsetOpt = Annotated[
    str | None, typer.Option("--offset", help="Signal offset from the center, e.g. -200k.")
]
DeemphOpt = Annotated[
    float | None, typer.Option("--deemph", help="FM de-emphasis µs: 50 (EU), 75 (US), 0 off.")
]
BandwidthOpt = Annotated[
    str | None, typer.Option("--bandwidth", "-b", help="Channel bandwidth, e.g. 12.5k.")
]
SquelchOpt = Annotated[
    float | None, typer.Option("--squelch", help="Mute below this channel power (dBFS).")
]
WavOpt = Annotated[
    Path | None, typer.Option("--output", "-o", help="Write a .wav instead of playing audio.")
]
VolumeOpt = Annotated[float, typer.Option("--volume", help="Playback gain (linear).")]


def _audio_sinks(wav: Path | None, rate: float, volume: float) -> "list[Sink[FloatArray]]":
    from radiokit.sinks import AudioSink, WavSink

    if wav is not None:
        return [WavSink(wav, round(rate))]
    return [AudioSink(round(rate), volume=volume)]


def _run_demod(
    source: "SampleSource",
    demod: "Demodulator",
    sinks: "Sequence[Sink[FloatArray]]",
    seconds: float | None,
    block: int,
    label: str,
) -> "tuple[PipelineResult, DemodSink]":
    from radiokit.pipeline import DemodSink, run_pipeline
    from radiokit.sinks import AudioUnavailableError

    dsink = DemodSink(demod, sinks)
    try:
        with console.status(label):
            res = run_pipeline(source, [dsink], duration_s=seconds, block_size=block)
    except AudioUnavailableError as exc:
        fail(str(exc))
    return res, dsink


@app.command()
def play(
    recording: Annotated[Path, typer.Argument(help="SigMF recording (or raw file).")],
    demod: DemodOpt = None,
    output: WavOpt = None,
    preset: PresetOpt = None,
    offset: OffsetOpt = None,
    deemph: DeemphOpt = None,
    bandwidth: BandwidthOpt = None,
    squelch: SquelchOpt = None,
    start: Annotated[str | None, typer.Option("--start", help="Skip into the file.")] = None,
    duration: Annotated[str | None, typer.Option("--duration", "-t")] = None,
    rate: Annotated[str | None, typer.Option("--rate", "-r", help="Raw files only.")] = None,
    volume: VolumeOpt = 1.0,
) -> None:
    """Demodulate a recording to the speakers, or to a .wav with -o."""
    from radiokit.cli.common import demod_settings, rate_opt
    from radiokit.demod import from_settings
    from radiokit.sources.file import FileSource

    p = load_preset(preset)
    ds = demod_settings(p, mode=demod, offset=offset, deemph=deemph, bandwidth=bandwidth,
                        squelch=squelch)  # fmt: skip
    try:
        src = FileSource(
            recording,
            sample_rate=rate_opt(rate),
            start_s=duration_opt(start) or 0.0,
            duration_s=duration_opt(duration),
        )
        dem = from_settings(ds, src.sample_rate)
    except (FileNotFoundError, ValueError) as exc:
        fail(str(exc))
    console.print(
        f"{ds.mode.upper()} demod of {escape(str(recording))} ({format_freq(src.center_freq)}"
        f"{f' {ds.offset_hz / 1e3:+g} kHz' if ds.offset_hz else ''}, "
        f"{format_duration(src.num_samples / src.sample_rate)}) → "
        + (escape(str(output)) if output else "speakers")
    )
    res, dsink = _run_demod(src, dem, _audio_sinks(output, dem.output_rate, volume), None,
                            65536, "demodulating…")  # fmt: skip
    console.print(
        f"[green]Done:[/] {format_duration(dsink.audio_samples / dem.output_rate)} of audio "
        f"at {dem.output_rate:g} Hz" + (" (stopped)" if res.interrupted else "")
    )


@app.command()
def listen(
    freq: FreqOpt = None,
    demod: DemodOpt = None,
    preset: PresetOpt = None,
    rate: RateOpt = None,
    gain: GainOpt = None,
    offset: OffsetOpt = None,
    deemph: DeemphOpt = None,
    bandwidth: BandwidthOpt = None,
    squelch: SquelchOpt = None,
    output: WavOpt = None,
    duration: Annotated[str | None, typer.Option("--duration", "-t")] = None,
    ppm: PpmOpt = None,
    bias_tee: BiasOpt = None,
    direct_sampling: DirectOpt = None,
    lo_offset: LoOffsetOpt = None,
    device: DeviceOpt = None,
    volume: VolumeOpt = 1.0,
    simulate: SimOpt = False,
) -> None:
    """Live demodulation to the speakers (or a .wav with -o). Stop with Ctrl+C."""
    from radiokit.cli.common import demod_settings
    from radiokit.demod import from_settings

    p = load_preset(preset)
    rs = radio_settings(
        p, freq=freq, rate=rate, gain=gain, ppm=ppm, bias_tee=bias_tee,
        direct_sampling=direct_sampling, lo_offset=lo_offset, device=device,
    )  # fmt: skip
    ds = demod_settings(p, mode=demod, offset=offset, deemph=deemph, bandwidth=bandwidth,
                        squelch=squelch)  # fmt: skip
    try:
        dem = from_settings(ds, rs.sample_rate)
    except ValueError as exc:
        fail(str(exc))
    # ~50 ms blocks keep latency low; whole 16 KiB USB transfers (8192 samples) for the dongle.
    block = max(8192, int(rs.sample_rate * 0.05) // 8192 * 8192)
    source = live_source(rs, simulate, realtime=output is None)
    open_source_or_fail(source)
    to = escape(str(output)) if output else "speakers"
    console.print(
        f"Listening: {ds.mode.upper()} {format_freq(rs.center_freq + ds.offset_hz)}"
        f"{' (simulated)' if simulate else ''} → {to}  (Ctrl+C to stop)"
    )
    try:
        res, _ = _run_demod(source, dem, _audio_sinks(output, dem.output_rate, volume),
                            duration_opt(duration), block, "receiving…")  # fmt: skip
    finally:
        source.close()
    console.print(f"Stopped after {format_duration(res.samples / rs.sample_rate)}.")
    if res.dropped_samples:
        console.print(f"[yellow]{res.dropped_samples:,} samples dropped[/]")


# --- spectrum / scan ------------------------------------------------------------------------
def _use_backend(headless: bool) -> None:
    """Pick a matplotlib backend: Agg for files, otherwise require a display."""
    import os

    import matplotlib

    if headless:
        matplotlib.use("Agg")
    elif not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        fail("no display available: save to a file with -o out.png")


def _signals_table(signals: "Sequence[DetectedSignal]", title: str) -> Table:
    t = Table(title=title)
    for col in ("Center", "Peak at", "Peak (dBFS)", "SNR (dB)", "Bandwidth"):
        t.add_column(col, justify="right")
    for sig in signals:
        bw = sig.bandwidth_hz
        t.add_row(
            f"{sig.center_hz / 1e6:.4f} MHz",
            f"{sig.freq_hz / 1e6:.4f}",
            f"{sig.peak_db:.1f}",
            f"{sig.snr_db:.1f}",
            f"{bw / 1e3:.1f} kHz" if bw < 1e6 else f"{bw / 1e6:.2f} MHz",
        )
    return t


@app.command()
def spectrum(
    freq: FreqOpt = None,
    file: Annotated[
        Path | None, typer.Option("--file", help="Analyze a recording instead of live input.")
    ] = None,
    live: Annotated[bool, typer.Option("--live", help="Open a live spectrum/waterfall.")] = False,
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="Save the plot (PNG/SVG/PDF).")
    ] = None,
    preset: PresetOpt = None,
    rate: RateOpt = None,
    gain: GainOpt = None,
    nfft: Annotated[int, typer.Option(help="FFT size (resolution = rate / nfft).")] = 2048,
    duration: Annotated[
        str | None, typer.Option("--duration", "-t", help="Signal to analyze (default 1s).")
    ] = None,
    threshold: Annotated[float, typer.Option(help="Signal detection threshold (dB).")] = 10.0,
    ppm: PpmOpt = None,
    bias_tee: BiasOpt = None,
    direct_sampling: DirectOpt = None,
    lo_offset: LoOffsetOpt = None,
    device: DeviceOpt = None,
    simulate: SimOpt = False,
) -> None:
    """Power spectrum + waterfall, live or from a file; lists detected signals."""
    import numpy as np

    from radiokit.analysis import analyze_source, detect_signals, suppress_dc
    from radiokit.sources.base import SampleSource
    from radiokit.sources.file import FileSource

    if nfft < 16 or nfft & (nfft - 1):
        fail("--nfft must be a power of two >= 16")
    source: SampleSource
    if file is not None:
        try:
            source = FileSource(file, realtime=live, loop=live)
        except (FileNotFoundError, ValueError) as exc:
            fail(str(exc))
    else:
        rs = radio_settings(
            load_preset(preset), freq=freq, rate=rate, gain=gain, ppm=ppm, bias_tee=bias_tee,
            direct_sampling=direct_sampling, lo_offset=lo_offset, device=device,
        )  # fmt: skip
        source = live_source(rs, simulate, realtime=live)
        open_source_or_fail(source)

    if live:
        _use_backend(headless=False)
        from radiokit.viz.live import LiveSpectrum

        console.print("Live view: close the window (or Ctrl+C) to stop.")
        try:
            LiveSpectrum(source, nfft=nfft).run()
        except RuntimeError as exc:
            fail(str(exc))
        finally:
            source.close()
        return

    _use_backend(headless=output is not None)
    seconds = duration_opt(duration)
    if seconds is None and file is None:
        seconds = 1.0
    n = int(seconds * source.sample_rate) if seconds else None
    try:
        with console.status("analyzing…"):
            report = analyze_source(source, num_samples=n, nfft=nfft)
    except ValueError as exc:
        fail(str(exc))
    finally:
        source.close()
    spec = report.spectrum
    cleaned = suppress_dc(spec.power_db, 2)
    signals = detect_signals(spec.freqs, cleaned, threshold_db=threshold)
    floor = float(np.median(spec.power_db))
    console.print(
        f"{format_freq(spec.center_freq)} ± {spec.sample_rate / 2e6:g} MHz, "
        f"{format_duration(report.samples / spec.sample_rate)} analyzed, RBW "
        f"{spec.bin_hz / 1e3:.2f} kHz, noise floor {floor:.1f} dBFS/bin, "
        f"clipped {100 * report.clipped_fraction:.3f}%"
    )
    if report.clipped_fraction > 1e-4:
        console.print("[yellow]ADC clipping detected: reduce --gain[/]")
    console.print(_signals_table(signals, f"{len(signals)} signal(s) > {threshold:g} dB"))

    from radiokit.viz.static import plot_spectrum_and_waterfall, save_or_show

    title = f"{format_freq(spec.center_freq)}  ·  {spec.sample_rate / 1e6:g} MS/s" + (
        f"  ·  {file.name}" if file else ""
    )
    fig = plot_spectrum_and_waterfall(spec, report.waterfall, signals, title)
    save_or_show(fig, output)
    if output:
        console.print(f"[green]Saved[/] {escape(str(output))}")


@app.command()
def scan(
    start: Annotated[str, typer.Option("--start", help="Start frequency, e.g. 88M.")],
    stop: Annotated[str, typer.Option("--stop", help="Stop frequency, e.g. 108M.")],
    step: Annotated[
        str | None, typer.Option("--step", help="Slice per tuning step (default 0.8 × rate).")
    ] = None,
    rate: RateOpt = None,
    gain: GainOpt = None,
    nfft: Annotated[int, typer.Option(help="FFT size per step.")] = 1024,
    averages: Annotated[int, typer.Option(help="FFT frames averaged per step.")] = 32,
    threshold: Annotated[float, typer.Option(help="Detection threshold above floor (dB).")] = 10.0,
    merge_gap: Annotated[
        str, typer.Option("--merge-gap", help="Merge detections closer than this.")
    ] = "25k",
    plot: Annotated[Path | None, typer.Option("--plot", help="Save a plot (PNG/SVG).")] = None,
    csv: Annotated[
        Path | None, typer.Option("--csv", help="Write detected signals as CSV.")
    ] = None,
    show: Annotated[bool, typer.Option("--show", help="Open the plot in a window.")] = False,
    ppm: PpmOpt = None,
    direct_sampling: DirectOpt = None,
    device: DeviceOpt = None,
    simulate: SimOpt = False,
) -> None:
    """Sweep a frequency range and list signals above the noise floor."""
    from radiokit.analysis.scanner import scan as do_scan
    from radiokit.cli.common import freq_opt

    f0, f1 = freq_opt(start), freq_opt(stop)
    assert f0 is not None and f1 is not None
    rs = radio_settings(
        None, freq=start, rate=rate, gain=gain, ppm=ppm, direct_sampling=direct_sampling,
        device=device,
    )  # fmt: skip
    source = live_source(rs, simulate, realtime=False)
    open_source_or_fail(source)
    step_hz = freq_opt(step)
    try:
        with Progress(console=console, transient=True) as progress:
            task = progress.add_task("scanning", total=None)

            def cb(i: int, total: int, fc: float) -> None:
                progress.update(task, total=total, completed=i,
                                description=f"scanning {format_freq(fc)}")  # fmt: skip

            result = do_scan(
                source, f0, f1, step_hz, nfft=nfft, averages=averages,
                threshold_db=threshold, merge_gap_hz=freq_opt(merge_gap) or 0.0, progress=cb,
            )  # fmt: skip
    except ValueError as exc:
        fail(str(exc))
    finally:
        source.close()
    for note in result.notes:
        console.print(f"[yellow]note:[/] {note}")
    console.print(
        f"Scanned {format_freq(f0)} – {format_freq(f1)} in {len(result.centers)} steps, "
        f"RBW {result.rbw_hz / 1e3:.2f} kHz"
    )
    console.print(_signals_table(result.signals, f"{len(result.signals)} signal(s)"))
    if csv:
        import csv as csvmod

        csv.parent.mkdir(parents=True, exist_ok=True)
        with csv.open("w", newline="") as fh:
            w = csvmod.writer(fh)
            w.writerow(["center_hz", "peak_hz", "peak_dbfs", "snr_db", "lower_hz", "upper_hz",
                        "bandwidth_hz"])  # fmt: skip
            for sig in result.signals:
                w.writerow([f"{sig.center_hz:.0f}", f"{sig.freq_hz:.0f}", f"{sig.peak_db:.2f}",
                            f"{sig.snr_db:.2f}",
                            f"{sig.lower_hz:.0f}", f"{sig.upper_hz:.0f}",
                            f"{sig.bandwidth_hz:.0f}"])  # fmt: skip
        console.print(f"[green]Saved[/] {escape(str(csv))}")
    if plot or show:
        _use_backend(headless=not show)
        from radiokit.viz.static import plot_scan, save_or_show

        fig = plot_scan(result)
        if plot:
            fig.savefig(plot, dpi=120)
            console.print(f"[green]Saved[/] {escape(str(plot))}")
        save_or_show(fig, None if show else plot)


# --- decoders ------------------------------------------------------------------------------
def _parse_options(items: list[str] | None) -> dict[str, object]:
    """``["min_snr_db=15", "bandwidth_hz=200k"]`` → typed dict (number, freq, bool or str)."""
    from radiokit.units import parse_freq

    out: dict[str, object] = {}
    for item in items or []:
        if "=" not in item:
            fail(f"--option must be key=value, got {item!r}")
        key, raw = (part.strip() for part in item.split("=", 1))
        value: object = raw
        if raw.lower() in ("true", "false"):
            value = raw.lower() == "true"
        elif raw.lower() == "none":
            value = None
        else:
            try:
                value = int(raw)
            except ValueError:
                try:
                    value = parse_freq(raw)
                except ValueError:
                    value = raw
        out[key] = value
    return out


@app.command()
def decoders() -> None:
    """List available decoders (built-in and installed plugins) and their options."""
    from radiokit.decoders import available_decoders

    table = Table(title="Decoders")
    table.add_column("Name", style="bold", no_wrap=True)
    table.add_column("Description", overflow="fold")
    table.add_column("Default preset", no_wrap=True)
    table.add_column("Options (default)", overflow="fold")
    for name, cls in available_decoders().items():
        opts = ", ".join(f"{k}={v}" for k, v in cls.option_help().items())
        table.add_row(
            escape(name), escape(cls.description), escape(cls.default_preset or ""), escape(opts)
        )
    console.print(table)


def _show_detection(d: "Detection", json_out: bool, nmea: bool = False) -> None:
    if nmea:
        for sentence in d.fields.get("nmea", ()):
            print(sentence, flush=True)
    elif json_out:
        print(json.dumps(d.to_dict()), flush=True)
    else:
        # What was received can contain anything, also "[/]".
        line = f"[bold]{d.time_s:9.4f}s[/] {escape(d.summary)}"
        console.print(line, soft_wrap=True, highlight=False)


def _decode_wav(
    cls: "type[Decoder]",
    file: Path,
    options: dict[str, object],
    json_out: bool,
    duration: float | None,
) -> None:
    """Run a decoder on demodulated audio."""
    from radiokit.sources.wav import WavReader

    try:
        with WavReader(file) as wav:
            decoder = cls.for_audio(wav.sample_rate, **options)
            if not json_out:
                where = escape(str(file))
                console.print(
                    f"Decoding [bold]{escape(cls.name)}[/] from {where}  (Ctrl+C to stop)"
                )
            limit = None if duration is None else round(duration * wav.sample_rate)
            count = 0
            try:
                for block in wav.blocks(limit):
                    for d in decoder.process_audio(block):
                        _show_detection(d, json_out)
                        count += 1
            except KeyboardInterrupt:
                pass
            for d in decoder.flush():
                _show_detection(d, json_out)
                count += 1
    except (OSError, TypeError, ValueError) as exc:
        fail(f"cannot decode {file}: {exc}")
    if not json_out:
        console.print(f"{count} detection(s) in {format_duration(wav.duration_s)} of audio")


@app.command()
def decode(
    decoder: Annotated[str, typer.Argument(help="Decoder name (see `radio decoders`).")],
    file: Annotated[
        Path | None,
        typer.Option("--file", help="Decode an IQ recording, or a WAV file (sstv, packet)."),
    ] = None,
    freq: FreqOpt = None,
    preset: PresetOpt = None,
    rate: RateOpt = None,
    gain: GainOpt = None,
    duration: Annotated[str | None, typer.Option("--duration", "-t")] = None,
    option: Annotated[
        list[str] | None,
        typer.Option("--option", "-O", help="Decoder option key=value (repeatable)."),
    ] = None,
    json_out: Annotated[bool, typer.Option("--json", help="One JSON object per line.")] = False,
    nmea: Annotated[
        bool, typer.Option("--nmea", help="AIVDM sentences for other programs (ais only).")
    ] = False,
    ppm: PpmOpt = None,
    bias_tee: BiasOpt = None,
    lo_offset: LoOffsetOpt = None,
    device: DeviceOpt = None,
    simulate: SimOpt = False,
) -> None:
    """Run a decoder on a recording (--file) or live input (--freq / --preset)."""
    from radiokit.decoders import Detection, get_decoder
    from radiokit.pipeline import DecoderSink, run_pipeline
    from radiokit.sources.base import SampleSource
    from radiokit.sources.file import FileSource

    try:
        cls = get_decoder(decoder)
    except KeyError as exc:
        fail(str(exc).strip('"'))
    if nmea and json_out:
        fail("choose either --json or --nmea")
    if nmea and not cls.nmea:
        fail(f"decoder {decoder!r} has no sentences for --nmea")
    options: dict[str, object] = {}
    source: SampleSource
    if file is not None and file.suffix.lower() == ".wav":
        _decode_wav(cls, file, _parse_options(option), json_out, duration_opt(duration))
        return
    if file is not None:
        p = load_preset(preset)
        try:
            source = FileSource(file)
        except (FileNotFoundError, ValueError) as exc:
            fail(str(exc))
    else:
        p = load_preset(preset or (None if freq else cls.default_preset))
        rs = radio_settings(p, freq=freq, rate=rate, gain=gain, ppm=ppm, bias_tee=bias_tee,
                            lo_offset=lo_offset, device=device)  # fmt: skip
        source = live_source(rs, simulate, realtime=True)
    if p is not None and p.decoder in (None, decoder):
        options.update(p.decoder_options)
    if source.center_freq and "center_freq" in cls.option_help():
        options["center_freq"] = source.center_freq
    demod = p.demod if p is not None else None
    if demod and demod.deemphasis_us is not None and "deemphasis_us" in cls.option_help():
        options["deemphasis_us"] = demod.deemphasis_us
    options.update(_parse_options(option))
    try:
        dec = cls(source.sample_rate, **options)
    except (TypeError, ValueError) as exc:
        fail(f"cannot create decoder {decoder!r}: {exc}")
    if file is None:
        open_source_or_fail(source)

    def show(d: Detection) -> None:
        _show_detection(d, json_out, nmea)

    quiet = json_out or nmea
    if not quiet:
        where = escape(str(file)) if file else format_freq(source.center_freq)
        console.print(f"Decoding [bold]{escape(decoder)}[/] from {where}  (Ctrl+C to stop)")
    sink = DecoderSink(dec, show)
    try:
        res = run_pipeline(source, [sink], duration_s=duration_opt(duration), block_size=65_536)
    finally:
        source.close()
    if not quiet:
        console.print(
            f"{len(sink.detections)} detection(s) in "
            f"{format_duration(res.samples / source.sample_rate)} of signal"
        )


# --- meteors ---------------------------------------------------------------------------------
#: As for ships: VHF has strong neighbors. A fixed gain, because an automatic one would hide echoes.
_METEOR_GAIN = "40"


def _choose_transmitter(transmitter: str | None, freq: str | None, fm: bool) -> "Transmitter":
    """What to listen to: an entry of the file, or just a frequency."""
    from radiokit.meteors.transmitters import Transmitter, load_transmitters

    if (transmitter is None) == (freq is None):
        fail("choose a transmitter with --transmitter ID (see --list), or give its --freq")
    if freq is not None:
        try:
            name = format_freq(parse_freq(freq))
            return Transmitter(id="own", name=name, freq=freq, kind="fm" if fm else "carrier")
        except ValueError as exc:
            fail(f"invalid frequency: {exc}")
    try:
        known = load_transmitters()
    except ValueError as exc:
        fail(str(exc))
    if transmitter not in known:
        fail(f"unknown transmitter {transmitter!r}; available: {', '.join(known)}")
    return known[transmitter]


def _list_transmitters() -> None:
    from radiokit.cli.meteors import stored_place
    from radiokit.meteors.geometry import dipole_leg_m, rank
    from radiokit.meteors.transmitters import load_transmitters

    try:
        known = load_transmitters()
    except ValueError as exc:
        fail(str(exc))
    place = stored_place()
    table = Table(title="Transmitters that meteors reflect")
    table.add_column("ID", style="bold", no_wrap=True)
    for col in ("Name", "Frequency", "Dipole leg", "Region"):
        table.add_column(col, no_wrap=True)
    table.add_column("For your location (calculated)" if place else "Received in", overflow="fold")
    notes = {t.id: t.coverage if t.on_air else "Reported as switched off." for t in known.values()}
    if place:
        prospects = rank(known.values(), place)
        known = {p.transmitter.id: p.transmitter for p in prospects}
        notes = {p.transmitter.id: p.sentence for p in prospects}
    for t in known.values():
        leg = f"{100 * dipole_leg_m(t.freq):.0f} cm"
        texts = (t.id, t.name, format_freq(t.freq), leg, t.region, notes[t.id])
        table.add_row(*map(escape, texts))  # (users can add their own)
    console.print(table)
    console.print(
        "None of these where you are? Use a distant FM station on a frequency that is empty at "
        "your place: --freq 91.2M --fm. This is less reliable."
    )


@app.command()
def meteors(
    transmitter: Annotated[
        str | None, typer.Option("--transmitter", "-T", help="Transmitter to listen to.")
    ] = None,
    list_them: Annotated[bool, typer.Option("--list", help="List the transmitters.")] = False,
    freq: Annotated[
        str | None, typer.Option("--freq", "-f", help="Or just a carrier's frequency.")
    ] = None,
    fm: Annotated[
        bool, typer.Option("--fm", help="With --freq: a distant FM station, not a carrier.")
    ] = False,
    duration: Annotated[
        str | None, typer.Option("--duration", "-t", help="e.g. 1h (default: until Ctrl+C).")
    ] = None,
    save: Annotated[
        Path | None,
        typer.Option("--save", help="Save the narrow band around the carrier (230 MB per hour)."),
    ] = None,
    file: Annotated[
        Path | None, typer.Option("--file", help="Look for echoes in a recording instead.")
    ] = None,
    gain: GainOpt = _METEOR_GAIN,
    ppm: PpmOpt = None,
    device: DeviceOpt = None,
    json_out: Annotated[bool, typer.Option("--json", help="One JSON object per line.")] = False,
    simulate: SimOpt = False,
) -> None:
    """Listen for meteors: short echoes of a distant transmitter."""
    from radiokit.cli.meteors import EchoPrinter, NarrowSaver
    from radiokit.meteors.channel import LISTEN_RATE, listening_center
    from radiokit.pipeline import run_pipeline
    from radiokit.sources.base import SampleSource
    from radiokit.sources.file import FileSource

    if list_them:
        _list_transmitters()
        return
    chosen = _choose_transmitter(transmitter, freq, fm)
    seconds = duration_opt(duration)
    source: SampleSource
    if save is not None and chosen.kind == "fm":
        fail("--save keeps a narrow band, which an FM station doesn't fit into")
    if file is not None:
        if save is not None:
            fail("--save is for listening, not for a recording")
        try:
            source = FileSource(file)
        except (FileNotFoundError, ValueError) as exc:
            fail(str(exc))
    else:
        settings = radio_settings(
            None, freq=str(listening_center(chosen.freq)), rate=str(LISTEN_RATE), gain=gain,
            ppm=ppm, device=device,
        )  # fmt: skip
        source = live_source(settings, simulate, realtime=True)
    try:
        printer = EchoPrinter(source, chosen, console, json_out=json_out)
    except ValueError as exc:
        fail(f"can't look for echoes in this: {exc}")
    if file is None:
        open_source_or_fail(source)
    saver = NarrowSaver(save, chosen, source.info()) if save is not None else None
    printer.on_narrow = saver
    if not json_out:
        where = f"[bold]{escape(chosen.name)}[/] on {format_freq(chosen.freq)}"
        console.print(f"Listening for echoes of {where}  (Ctrl+C to stop)")
        console.print("The first seconds are used to measure the noise.")
    try:
        with contextlib.ExitStack() as stack:
            if saver is not None:
                stack.enter_context(saver)
            result = run_pipeline(source, [printer], duration_s=seconds, block_size=16_384)
    except FileExistsError as exc:
        fail(f"{exc}")
    except RuntimeError as exc:  # unplugged, or the computer went to sleep
        fail(f"the radio stopped, so listening ended: {exc}")
    finally:
        source.close()
    if not json_out:
        printer.print_summary(result)
        if saver is not None:
            console.print(f"Saved the narrow band to {escape(str(saver.path))}")


@app.command()
def sensors(
    band: Annotated[str, typer.Option("--band", "-b", help="433, 868, 315 or 915 (MHz).")] = "433",
    freq: Annotated[
        str | None, typer.Option("--freq", "-f", help="Or a frequency of your choice.")
    ] = None,
    duration: Annotated[
        str | None, typer.Option("--duration", "-t", help="e.g. 10m (default: until Ctrl+C).")
    ] = None,
    file: Annotated[Path | None, typer.Option("--file", help="Decode a recording instead.")] = None,
    gain: GainOpt = None,
    ppm: PpmOpt = None,
    device: DeviceOpt = None,
    json_out: Annotated[bool, typer.Option("--json", help="One JSON object per line.")] = False,
    simulate: SimOpt = False,
) -> None:
    """Receive wireless sensors nearby: tyre pressure, weather, home, energy. Needs rtl_433."""
    from radiokit.cli.sensors import SensorPrinter, band_of
    from radiokit.pipeline import run_pipeline
    from radiokit.sensors import BANDS, Rtl433Error, custom_band
    from radiokit.sensors.bands import GAIN_DB, RATE
    from radiokit.sensors.rtl433 import INSTALL_HINT, find
    from radiokit.sources.base import SampleSource
    from radiokit.sources.file import FileSource

    if find() is None:
        fail(
            "this needs rtl_433, a separate program that decodes the signals. On Debian and "
            f"Ubuntu: {INSTALL_HINT}"
        )
    if freq is None and band not in BANDS:
        fail(f"unknown band {band!r}. There are {', '.join(BANDS)}, or use --freq")
    hz = freq_opt(freq)
    chosen = BANDS[band] if hz is None else custom_band(hz)
    seconds = duration_opt(duration)
    source: SampleSource
    if file is not None:
        try:
            source = FileSource(file)
        except (FileNotFoundError, ValueError) as exc:
            fail(str(exc))
    else:
        settings = radio_settings(None, freq=str(chosen.center), rate=str(RATE),
                                  gain=gain or str(GAIN_DB), ppm=ppm, device=device)  # fmt: skip
        source = live_source(settings, simulate, realtime=True)
    try:
        if file is not None and hz is None:
            chosen = band_of(source)
        printer = SensorPrinter(source, chosen, console, json_out=json_out)
    except ValueError as exc:
        fail(f"can't look for sensors in this: {exc}")
    if file is None:
        open_source_or_fail(source)
    if not json_out:
        console.print(f"Listening for sensors on [bold]{chosen.name}[/]  (Ctrl+C to stop)")
        if file is None:
            console.print(
                "They transmit now and then, and only over some tens of meters. Hearing none is "
                "normal."
            )
    try:
        run_pipeline(source, [printer], duration_s=seconds, block_size=16_384)
    except Rtl433Error as exc:
        fail(str(exc))
    except RuntimeError as exc:  # unplugged, or the computer went to sleep
        fail(f"the radio stopped, so listening ended: {exc}")
    finally:
        source.close()
    if not json_out:
        console.print(f"{printer.messages} message(s) from {len(printer.sensors)} sensor(s)")


@app.command()
def ui(
    host: Annotated[str, typer.Option("--host", help="Address to listen on.")] = "127.0.0.1",
    port: Annotated[
        int, typer.Option("--port", min=0, max=65535, help="0 = any free port.")
    ] = 8073,
    allow_host: Annotated[
        list[str] | None,
        typer.Option("--allow-host", help="Extra host name browsers may use (repeatable)."),
    ] = None,
    freq: FreqOpt = None,
    preset: PresetOpt = None,
    rate: RateOpt = None,
    gain: GainOpt = None,
    ppm: PpmOpt = None,
    direct_sampling: DirectOpt = None,
    device: DeviceOpt = None,
    simulate: SimOpt = False,
    recordings: Annotated[
        Path, typer.Option("--recordings", help="Folder to record to and play from.")
    ] = Path("recordings"),
    open_browser: Annotated[
        bool, typer.Option("--open/--no-open", help="Open the page in your browser.")
    ] = True,
) -> None:
    """Open the browser interface: a live waterfall and receiver served from this computer.

    The receiver starts right away with --simulate, --freq or --preset; otherwise choose a
    source in the browser.
    """
    try:
        from radiokit.server.config import SourceConfig, SourceKind, receiver_for
        from radiokit.server.runner import bind, browser_available, serve
        from radiokit.server.security import is_loopback
    except ModuleNotFoundError as exc:
        fail(
            f"the browser interface needs extra packages ({exc.name} is missing). Install them "
            "with `uv sync --extra ui` or `pip install 'radiokit[ui]'`"
        )
    p = load_preset(preset or (None if freq else "fm_broadcast"))
    settings = radio_settings(p, freq=freq, rate=rate, gain=gain, ppm=ppm,
                              direct_sampling=direct_sampling, device=device)  # fmt: skip
    try:
        receiver = receiver_for(p, settings.center_freq)
        kind: SourceKind = "simulated" if simulate else "rtlsdr"
        config = SourceConfig.from_radio(kind, settings, receiver)
    except ValidationError as exc:
        reasons = [e["msg"].removeprefix("Value error, ") for e in exc.errors()]
        fail(f"invalid radio settings: {'; '.join(reasons)}")
    try:
        sock = bind(host, port)
    except OSError as exc:
        fail(f"cannot listen on {host}:{port}: {exc.strerror or exc}. Try another --port")
    shown = "localhost" if host in ("0.0.0.0", "::") else f"[{host}]" if ":" in host else host
    url = f"http://{shown}:{sock.getsockname()[1]}/"
    if not is_loopback(host):
        console.print(
            "[bold yellow]warning:[/] anyone who can reach this address can control the radio; "
            "there is no password."
        )
    console.print(f"radiokit is running at [bold]{escape(url)}[/]  (Ctrl+C to stop)")
    serve(
        sock,
        host,
        config=config,
        receiver=receiver or receiver_for(None, settings.center_freq),
        autostart=simulate or freq is not None or preset is not None,
        extra_hosts=allow_host or (),
        recordings=recordings,
        preset_decoder=p.decoder if p else None,
        open_url=url if open_browser and browser_available() else None,
    )


if __name__ == "__main__":  # pragma: no cover
    app()
