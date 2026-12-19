"""Helpers shared by CLI commands: settings merging, source construction, output."""

from __future__ import annotations

import datetime as dt
import logging
import signal
import sys
import warnings
from pathlib import Path
from typing import Any, NoReturn

import typer
from rich.console import Console
from rich.logging import RichHandler
from rich.markup import escape

from radiokit.config.models import DemodSettings, Preset, RadioSettings
from radiokit.config.presets import get_preset
from radiokit.sources.base import SampleSource
from radiokit.units import parse_duration, parse_freq, parse_rate

console = Console()
err_console = Console(stderr=True)


def setup_logging(verbose: bool) -> None:
    """Route logging and warnings through rich."""
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(message)s",
        handlers=[RichHandler(console=err_console, show_path=verbose, show_time=False)],
        force=True,
    )
    logging.getLogger("matplotlib").setLevel(logging.WARNING)
    logging.getLogger("PIL").setLevel(logging.WARNING)
    logging.captureWarnings(True)
    warnings.simplefilter("default")
    # Treat SIGTERM like Ctrl+C so that sources/sinks clean up (bias tee off, metadata written).
    if sys.platform != "win32":
        signal.signal(signal.SIGTERM, _raise_interrupt)


def _raise_interrupt(signum: int, frame: Any) -> None:
    raise KeyboardInterrupt


def fail(msg: str, code: int = 1) -> NoReturn:
    """Print an error and exit."""
    err_console.print(f"[bold red]error:[/] {escape(msg)}")
    raise typer.Exit(code)


def freq_opt(value: str | None) -> float | None:
    """Parse an optional human-friendly frequency, exiting on error."""
    if value is None:
        return None
    try:
        return parse_freq(value)
    except ValueError as exc:
        fail(str(exc))


def rate_opt(value: str | None) -> float | None:
    """Parse an optional sample rate, exiting on error."""
    if value is None:
        return None
    try:
        return parse_rate(value)
    except ValueError as exc:
        fail(str(exc))


def duration_opt(value: str | None) -> float | None:
    """Parse an optional duration, exiting on error."""
    if value is None:
        return None
    try:
        return parse_duration(value)
    except ValueError as exc:
        fail(str(exc))


def load_preset(name: str | None) -> Preset | None:
    """Look up a preset (or exit with the list of valid names)."""
    if not name:
        return None
    try:
        return get_preset(name)
    except (KeyError, ValueError) as exc:
        fail(str(exc).strip('"'))


def radio_settings(
    preset: Preset | None,
    *,
    freq: str | None = None,
    rate: str | None = None,
    gain: str | None = None,
    ppm: int | None = None,
    bias_tee: bool | None = None,
    direct_sampling: int | None = None,
    lo_offset: str | None = None,
    dc_block: bool | None = None,
    device: int | None = None,
    default_rate: float = 2.4e6,
) -> RadioSettings:
    """Merge preset values with command-line overrides into validated :class:`RadioSettings`."""
    base: dict[str, Any] = preset.radio.model_dump() if preset else {"sample_rate": default_rate}
    overrides: dict[str, Any] = {
        "center_freq": freq_opt(freq),
        "sample_rate": rate_opt(rate),
        "gain": gain,
        "ppm": ppm,
        "bias_tee": bias_tee,
        "direct_sampling": direct_sampling,
        "lo_offset_hz": freq_opt(lo_offset),
        "dc_block": dc_block,
        "device_index": device,
    }
    base.update({k: v for k, v in overrides.items() if v is not None})
    if "center_freq" not in base:
        fail("no frequency given: use --freq (e.g. --freq 100.1M) or --preset")
    try:
        return RadioSettings(**base)
    except Exception as exc:
        fail(f"invalid radio settings: {exc}")


def demod_settings(
    preset: Preset | None,
    *,
    mode: str | None = None,
    offset: str | None = None,
    deemph: float | None = None,
    bandwidth: str | None = None,
    squelch: float | None = None,
    audio_rate: int | None = None,
) -> DemodSettings:
    """Merge preset demod settings with overrides."""
    base: dict[str, Any] = preset.demod.model_dump() if preset and preset.demod else {}
    overrides: dict[str, Any] = {
        "mode": mode,
        "offset_hz": freq_opt(offset),
        "deemphasis_us": deemph,
        "bandwidth_hz": freq_opt(bandwidth),
        "squelch_db": squelch,
        "audio_rate": audio_rate,
    }
    base.update({k: v for k, v in overrides.items() if v is not None})
    try:
        return DemodSettings(**base)
    except Exception as exc:
        fail(f"invalid demod settings: {exc}")


def live_source(settings: RadioSettings, simulate: bool, realtime: bool = True) -> SampleSource:
    """An :class:`RtlSdrSource`, or a :class:`SyntheticSource` of :func:`default_scene` when
    ``simulate`` is set (no hardware needed)."""
    if simulate:
        from radiokit.sources.synthetic import SyntheticSource, default_scene

        return SyntheticSource(
            settings.sample_rate,
            settings.center_freq,
            default_scene(),
            # ~1 LSB of the 8-bit ADC, like a dongle at sensible gain (dithers quantization)
            noise_dbfs=-42,
            realtime=realtime,
            emulate_rtlsdr=True,
            lo_offset_hz=settings.lo_offset_hz,
            seed=int(dt.datetime.now().timestamp()),
        )
    from radiokit.sources.rtlsdr import RtlSdrSource

    return RtlSdrSource.from_settings(settings)


def default_output(stem: str) -> Path:
    """``recordings/<stem>_<UTC timestamp>``."""
    ts = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    return Path("recordings") / f"{stem}_{ts}"


def open_source_or_fail(source: SampleSource) -> None:
    """Open a source, turning hardware errors into friendly CLI errors."""
    from radiokit.device import LibrtlsdrUnavailableError

    try:
        source.open()
    except LibrtlsdrUnavailableError as exc:
        fail(f"{exc}\n(no hardware? add --simulate to try the command with a virtual radio)")
    except RuntimeError as exc:
        fail(str(exc))
