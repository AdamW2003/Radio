"""Amplitude demodulation (envelope detector) for DSB-AM, e.g. VHF airband and MW/SW broadcast.

A DSB-AM signal is ``A·(1 + m·a(t))·exp(jθ)``. Its magnitude ``|x|`` recovers
``A·(1 + m·a(t))`` regardless of carrier phase or small mistuning. A software AGC first
normalizes the carrier to 1, so the audio level is independent of signal strength. A DC
blocker then removes the carrier term, leaving ``m·a(t)``.
"""

from __future__ import annotations

import numpy as np

from radiokit.demod.base import Demodulator, register_demodulator
from radiokit.dsp.agc import Agc
from radiokit.dsp.dc import DcBlocker
from radiokit.dsp.types import ComplexArray, FloatArray

__all__ = ["AmDemod"]


@register_demodulator
class AmDemod(Demodulator):
    """Envelope AM demodulator.

    Defaults: 10 kHz channel (±5 kHz audio), 5 kHz audio low-pass, AGC attack 0.1 s and
    decay 0.5 s.

    Args:
        agc_time_s: AGC decay time constant.
        agc_attack_s: AGC attack time constant. It must be long compared with the lowest audio
            period, otherwise the AGC follows the modulation and distorts it.
        (Other arguments as :class:`~radiokit.demod.base.Demodulator`.)
    """

    name = "am"
    default_bandwidth = 10e3
    default_audio_cutoff = 5e3

    def __init__(
        self,
        input_rate: float,
        audio_rate: int = 48_000,
        offset_hz: float = 0.0,
        bandwidth_hz: float | None = None,
        squelch_db: float | None = None,
        audio_cutoff_hz: float | None = None,
        agc_time_s: float = 0.5,
        agc_attack_s: float = 0.1,
        deemphasis_us: float | None = None,  # accepted for a uniform API; unused for AM
    ) -> None:
        super().__init__(
            input_rate, audio_rate, offset_hz, bandwidth_hz, squelch_db, audio_cutoff_hz
        )
        self.agc_time_s = agc_time_s
        self.agc_attack_s = agc_attack_s
        self._make_state()

    def _make_state(self) -> None:
        self.agc = Agc(
            self.channel_rate,
            target=1.0,
            time_constant_s=self.agc_time_s,
            attack_time_s=self.agc_attack_s,
        )
        self.dc = DcBlocker(self.channel_rate, cutoff_hz=30.0)

    def demodulate(self, channel: ComplexArray) -> FloatArray:
        env = np.abs(self.agc.process(channel)).astype(np.float32)
        out: FloatArray = self.dc.process(env)
        return out

    def _reset_demod(self) -> None:
        self._make_state()

    def _on_new_signal(self) -> None:
        self.agc.reset()
