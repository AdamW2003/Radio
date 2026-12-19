"""RTL-SDR device discovery, capabilities and safe open/close.

``pyrtlsdr`` loads ``librtlsdr`` with ctypes **at import time**, so it is only imported inside
functions here. Without the library everything else in radiokit (files, synthetic sources,
DSP, tests) keeps working; only hardware access raises :class:`LibrtlsdrUnavailableError`.

RTL-SDR Blog V3 facts encoded here:

* RTL2832U + R820T2 (reported by librtlsdr as "R820T"), 8-bit ADC, 1 PPM TCXO.
* Tuning ~24-1766 MHz; HF 0.5-28.8 MHz via direct sampling on the Q branch (mode 2).
* Valid sample rates 225-300 kS/s and 900 kS/s-3.2 MS/s; >2.4 MS/s may drop samples.
* 4.5 V bias tee on the SMA port, switchable in software (needs the rtl-sdr-blog driver).
"""

from __future__ import annotations

import contextlib
import logging
import warnings
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "MAX_RELIABLE_RATE",
    "TUNER_NAMES",
    "DeviceInfo",
    "LibrtlsdrUnavailableError",
    "check_frequency",
    "check_sample_rate",
    "diagnose",
    "hardware_available",
    "list_devices",
    "load_rtlsdr",
    "open_rtlsdr",
    "rtlsdr_device",
]

log = logging.getLogger(__name__)

# --- RTL-SDR Blog V3 capabilities ------------------------------------------------------------
TUNER_FREQ_RANGE = (24e6, 1766e6)
DIRECT_SAMPLING_RANGE = (0.5e6, 28.8e6)
VALID_RATE_RANGES = ((225_001.0, 300_000.0), (900_001.0, 3_200_000.0))
MAX_RELIABLE_RATE = 2.4e6
DEFAULT_RATE = 2.4e6
USB_IDS = ("0bda:2838", "0bda:2832")

#: librtlsdr ``enum rtlsdr_tuner`` values.
TUNER_NAMES = {
    0: "unknown",
    1: "E4000",
    2: "FC0012",
    3: "FC0013",
    4: "FC2580",
    5: "R820T/R820T2",
    6: "R828D",
}

_LIBUSB_HINTS = {
    -3: "access denied: install the udev rules (scripts/install-udev-rules.sh) and replug, "
    "or check you are in the 'plugdev' group",
    -6: "device busy: the DVB-T kernel driver has claimed it (usb_claim_interface error -6). "
    "Run scripts/blacklist-dvb-driver.sh, or `sudo rmmod dvb_usb_rtl28xxu`, then replug. "
    "Also make sure no other program (rtl_tcp, gqrx, SDR++) is using it.",
    -4: "device disconnected",
}


class LibrtlsdrUnavailableError(RuntimeError):
    """``librtlsdr`` (or ``pyrtlsdr``) could not be loaded."""


def check_sample_rate(rate: float, *, warn: bool = True) -> None:
    """Validate an RTL2832U sample rate.

    Raises:
        ValueError: If the rate is outside the ranges the RTL2832U resampler supports.
    """
    if not any(lo <= rate <= hi for lo, hi in VALID_RATE_RANGES):
        raise ValueError(
            f"sample rate {rate / 1e6:.4g} MS/s is not supported by the RTL2832U; use "
            "225-300 kS/s or 0.9-3.2 MS/s (2.048 or 2.4 MS/s recommended)"
        )
    if warn and rate > MAX_RELIABLE_RATE:
        warnings.warn(
            f"{rate / 1e6:.4g} MS/s exceeds 2.4 MS/s; expect dropped samples on many hosts",
            stacklevel=2,
        )


def check_frequency(freq: float, direct_sampling: int = 0) -> None:
    """Warn if ``freq`` is outside the V3's range for the chosen sampling mode."""
    lo, hi = DIRECT_SAMPLING_RANGE if direct_sampling else TUNER_FREQ_RANGE
    if not lo <= freq <= hi:
        hint = (
            " (below 24 MHz use direct_sampling=2 / --direct-sampling 2)"
            if not direct_sampling and freq < TUNER_FREQ_RANGE[0]
            else ""
        )
        warnings.warn(
            f"{freq / 1e6:.4f} MHz is outside the {lo / 1e6:g}-{hi / 1e6:g} MHz range for "
            f"{'direct sampling' if direct_sampling else 'the R820T2 tuner'}{hint}",
            stacklevel=2,
        )


# --- lazy library loading ---------------------------------------------------------------------
def load_rtlsdr() -> Any:
    """Import and return the ``rtlsdr`` module (pyrtlsdr), or raise a helpful error.

    pyrtlsdr binds some newer symbols (e.g. ``rtlsdr_set_bias_tee``) at import, so an old
    distro librtlsdr fails with ``AttributeError``; the rtl-sdr-blog fork provides them.
    """
    try:
        import rtlsdr
    except (ImportError, OSError) as exc:
        raise LibrtlsdrUnavailableError(
            "librtlsdr not found. Install the rtl-sdr-blog driver "
            "(scripts/build-librtlsdr-blog.sh, see docs/linux-setup.md). "
            f"Details: {exc}"
        ) from exc
    except AttributeError as exc:
        raise LibrtlsdrUnavailableError(
            "the installed librtlsdr is too old (missing a function pyrtlsdr needs, e.g. bias "
            "tee). Install the rtl-sdr-blog fork: scripts/build-librtlsdr-blog.sh. "
            f"Details: {exc}"
        ) from exc
    return rtlsdr


def hardware_available() -> bool:
    """True if librtlsdr loads and at least one device is attached."""
    try:
        rtlsdr = load_rtlsdr()
        return int(rtlsdr.librtlsdr.rtlsdr_get_device_count()) > 0
    except LibrtlsdrUnavailableError:
        return False


def _explain(exc: BaseException) -> str:
    code = getattr(exc, "errno", None)
    hint = _LIBUSB_HINTS.get(code) if isinstance(code, int) else None
    return f"{exc} ({hint})" if hint else str(exc)


def open_rtlsdr(device_index: int = 0, serial: str | None = None) -> Any:
    """Open a dongle and return the pyrtlsdr ``RtlSdr`` object.

    Raises:
        LibrtlsdrUnavailableError: librtlsdr is missing.
        RuntimeError: No device / device busy / permission denied, with a fix-it hint.
    """
    rtlsdr = load_rtlsdr()
    count = int(rtlsdr.librtlsdr.rtlsdr_get_device_count())
    if count == 0:
        raise RuntimeError(
            "no RTL-SDR found. Is it plugged in? Check `lsusb | grep -i rtl` "
            f"(USB IDs {', '.join(USB_IDS)}) and run `radio doctor`."
        )
    try:
        return rtlsdr.RtlSdr(device_index=device_index, serial_number=serial)
    except Exception as exc:
        raise RuntimeError(f"could not open RTL-SDR #{device_index}: {_explain(exc)}") from exc


@contextlib.contextmanager
def rtlsdr_device(device_index: int = 0, serial: str | None = None) -> Iterator[Any]:
    """Context manager yielding an open ``RtlSdr`` that is always closed afterwards."""
    sdr = open_rtlsdr(device_index, serial)
    try:
        yield sdr
    finally:
        with contextlib.suppress(Exception):
            sdr.close()


# --- discovery --------------------------------------------------------------------------------
@dataclass
class DeviceInfo:
    """What we know about an attached dongle."""

    index: int
    name: str
    manufacturer: str = ""
    product: str = ""
    serial: str = ""
    tuner: str | None = None
    gains_db: list[float] = field(default_factory=list)
    error: str | None = None


def list_devices(probe: bool = True) -> list[DeviceInfo]:
    """Enumerate attached RTL-SDR devices.

    Args:
        probe: Briefly open each device to read its tuner type and gain table. Devices in
            use by another program report an ``error`` instead.
    """
    from ctypes import c_ubyte

    rtlsdr = load_rtlsdr()
    lib = rtlsdr.librtlsdr
    out: list[DeviceInfo] = []
    for i in range(int(lib.rtlsdr_get_device_count())):
        raw_name = lib.rtlsdr_get_device_name(i)
        name = raw_name.decode(errors="replace") if isinstance(raw_name, bytes) else str(raw_name)
        bufs = [(c_ubyte * 256)() for _ in range(3)]
        strings = ["", "", ""]
        if lib.rtlsdr_get_device_usb_strings(i, *bufs) == 0:
            strings = ["".join(chr(b) for b in buf if b) for buf in bufs]
        info = DeviceInfo(
            index=i, name=name, manufacturer=strings[0], product=strings[1], serial=strings[2]
        )
        if probe:
            try:
                with rtlsdr_device(i) as sdr:
                    info.tuner = TUNER_NAMES.get(int(sdr.get_tuner_type()), "unknown")
                    info.gains_db = [g / 10 for g in sdr.get_gains()]
            except Exception as exc:
                info.error = _explain(exc)
        out.append(info)
    return out


# --- environment diagnosis --------------------------------------------------------------------
@dataclass
class Check:
    """One result of :func:`diagnose`."""

    name: str
    ok: bool | None  # None = informational / could not determine
    detail: str


def diagnose() -> list[Check]:
    """Check the Linux setup: library, kernel driver, udev rules, devices, audio."""
    checks: list[Check] = []
    try:
        rtlsdr = load_rtlsdr()
        lib = rtlsdr.librtlsdr
        path = getattr(lib, "_name", "?")
        checks.append(Check("librtlsdr", True, f"loaded ({path})"))
        try:
            lib.rtlsdr_set_bias_tee  # noqa: B018 - probe symbol
            checks.append(Check("bias-tee support", True, "rtlsdr_set_bias_tee available"))
        except AttributeError:
            checks.append(Check("bias-tee support", False, "old librtlsdr; install rtl-sdr-blog"))
        n = int(lib.rtlsdr_get_device_count())
        checks.append(
            Check("devices", n > 0, f"{n} RTL-SDR device(s) found" if n else "no device found")
        )
        if n:
            for d in list_devices(probe=True):
                ok = d.error is None
                detail = f"#{d.index} {d.name}: tuner {d.tuner}" if ok else f"#{d.index}: {d.error}"
                checks.append(Check(f"open device #{d.index}", ok, detail))
    except LibrtlsdrUnavailableError as exc:
        checks.append(Check("librtlsdr", False, str(exc)))

    modules = Path("/proc/modules")
    if modules.exists():
        loaded = {line.split()[0] for line in modules.read_text().splitlines() if line}
        bad = sorted(loaded & {"dvb_usb_rtl28xxu", "rtl2832", "rtl2832_sdr", "rtl2830"})
        checks.append(
            Check(
                "DVB-T kernel driver",
                not bad,
                f"loaded: {', '.join(bad)}; run scripts/blacklist-dvb-driver.sh"
                if bad
                else "not loaded",
            )
        )
    rules = [
        p
        for d in (
            Path("/etc/udev/rules.d"),
            Path("/lib/udev/rules.d"),
            Path("/usr/lib/udev/rules.d"),
        )
        if d.is_dir()
        for p in d.glob("*rtl*")
    ]
    checks.append(
        Check(
            "udev rules",
            bool(rules) or None,
            ", ".join(str(p) for p in rules) if rules else "none found (non-root access may fail)",
        )
    )
    try:
        from radiokit.sinks.audio import load_sounddevice

        sd = load_sounddevice()
        checks.append(Check("audio (PortAudio)", True, f"default output: {sd.default.device}"))
    except Exception as exc:
        checks.append(Check("audio (PortAudio)", None, str(exc)))
    return checks
