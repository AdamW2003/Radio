"""SSTV (slow-scan television) decoder: PD120, PD180 and Robot 36 pictures from FM.

The FM demodulator in here is separate from anything used for listening, so volume, squelch and
de-emphasis don't affect the pictures. The picture decoding itself, with references for all
timings, is in :mod:`radiokit.sstv`.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from radiokit.decoders.base import Decoder, Detection, register_decoder
from radiokit.demod.fm import NbfmDemod
from radiokit.dsp.types import ComplexArray, FloatArray
from radiokit.sstv.modes import find_mode
from radiokit.sstv.picture import save_png
from radiokit.sstv.receiver import SstvImage, SstvReceiver

__all__ = ["SstvDecoder"]

_AUDIO_RATE = 48_000
_STEP_S = 0.05


@register_decoder
class SstvDecoder(Decoder):
    """SSTV pictures (PD120, PD180, Robot 36) sent with FM, as by the ISS.

    Args:
        sample_rate: IQ sample rate.
        mode: ``auto`` (from the VIS code, or from the line sync when joining mid-picture), or
            ``pd120``, ``pd180``, ``robot36``.
        offset_hz: Position of the FM signal relative to the center of the IQ.
        bandwidth_hz: Channel width. 5 kHz deviation needs about 15 kHz; the rest allows for
            Doppler shift.
        output: Folder to save pictures to (PNG). ``None`` saves nothing.
    """

    name = "sstv"
    description = "SSTV pictures: PD120, PD180, Robot 36 (e.g. from the ISS)"
    default_preset = "iss_sstv"
    min_sample_rate = 24e3

    def __init__(
        self,
        sample_rate: float,
        mode: str = "auto",
        offset_hz: float = 0.0,
        bandwidth_hz: float = 20e3,
        output: str | None = None,
    ) -> None:
        super().__init__(sample_rate)
        self._demod: NbfmDemod | None = NbfmDemod(
            sample_rate,
            audio_rate=_AUDIO_RATE,
            offset_hz=offset_hz,
            bandwidth_hz=min(bandwidth_hz, 0.9 * sample_rate),
        )
        self._setup(_AUDIO_RATE, mode, output)

    @classmethod
    def for_audio(
        cls,
        sample_rate: float,
        mode: str = "auto",
        output: str | None = None,
        **_ignored: Any,
    ) -> SstvDecoder:
        """A decoder for audio that has already been demodulated."""
        self = cls.__new__(cls)
        self.sample_rate = float(sample_rate)
        self._demod = None
        self._setup(sample_rate, mode, output)
        return self

    def _setup(self, audio_rate: float, mode: str, output: str | None) -> None:
        self.output = Path(output).expanduser() if output else None
        #: Hooks for live display; see :class:`~radiokit.sstv.SstvReceiver`.
        self.on_start: Callable[[SstvImage], Any] | None = None
        self.on_lines: Callable[[SstvImage, int, int], Any] | None = None
        self.on_finish: Callable[[SstvImage], Any] | None = None
        self.on_discard: Callable[[SstvImage], Any] | None = None
        self._found: list[Detection] = []
        self._receiver = SstvReceiver(
            audio_rate,
            None if mode == "auto" else find_mode(mode),
            on_start=lambda image: self.on_start and self.on_start(image),
            on_lines=lambda image, first, n: self.on_lines and self.on_lines(image, first, n),
            on_finish=self._finished,
            on_discard=lambda image: self.on_discard and self.on_discard(image),
            on_unsupported=self._unsupported,
        )
        self._step = round(self.sample_rate * _STEP_S)
        self._pending: ComplexArray = np.zeros(0, np.complex64)

    def retune(self, offset_hz: float) -> None:
        """Follow the signal (Doppler shift, or a change of the hardware frequency)."""
        if self._demod is not None:
            self._demod.retune(offset_hz)

    def process(self, iq: ComplexArray) -> list[Detection]:
        """Decode a block of IQ. Works in fixed steps, so block sizes don't matter."""
        assert self._demod is not None, "made for audio: use process_audio()"
        x = np.concatenate([self._pending, iq])
        whole = x.size - x.size % self._step
        for i in range(0, whole, self._step):
            self._receiver.process(self._demod.process(x[i : i + self._step]))
        self._pending = x[whole:].copy()
        return self._take()

    def process_audio(self, audio: FloatArray) -> list[Detection]:
        """Decode a block of audio."""
        self._receiver.process(audio)
        return self._take()

    def flush(self) -> list[Detection]:
        """Finish a picture in progress, keeping what was received."""
        if self._demod is not None and self._pending.size:
            self._receiver.process(self._demod.process(self._pending))
            self._pending = self._pending[:0]
        self._receiver.flush()
        return self._take()

    def reset(self) -> None:
        """Forget all state."""
        if self._demod is not None:
            self._demod.reset()
        self._pending = np.zeros(0, np.complex64)
        self._found = []
        self._receiver.reset()

    def _take(self) -> list[Detection]:
        found, self._found = self._found, []
        return found

    def _detection(self, at_s: float, summary: str, **fields: Any) -> Detection:
        return Detection(self.name, round(at_s * self.sample_rate), at_s, summary, fields)

    def _unsupported(self, code: int, at_s: float) -> None:
        text = f"SSTV picture in a mode that isn't supported (VIS code {code})"
        self._found.append(self._detection(at_s, text, vis=code, supported=False))

    def _finished(self, image: SstvImage) -> None:
        mode = image.mode
        fields: dict[str, Any] = {
            "mode": mode.name,
            "vis": mode.vis if image.from_vis else None,
            "width": mode.width,
            "height": mode.height,
            "lines": image.lines,
            "complete": image.complete,
            "slant_ppm": round(image.slant_ppm, 1),
            "quality": round(image.quality, 3),
        }
        if self.output is not None:
            self.output.mkdir(parents=True, exist_ok=True)
            stamp = f"{dt.datetime.now(dt.UTC):%Y%m%dT%H%M%SZ}"
            path = self.output / f"sstv_{mode.name}_{stamp}_{image.id}.png"
            save_png(path, image.rgb, mode=mode.label, lines=image.lines)
            fields["file"] = str(path)
        state = "complete" if image.complete else f"{image.lines} of {mode.height} lines"
        saved = f" → {fields['file']}" if "file" in fields else ""
        self._found.append(
            self._detection(
                image.started_s, f"{mode.label} picture, {state}{saved}", supported=True, **fields
            )
        )
        if self.on_finish:
            self.on_finish(image)
