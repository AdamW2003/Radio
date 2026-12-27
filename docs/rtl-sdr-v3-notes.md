# RTL-SDR Blog V3: hardware notes

The facts radiokit is built around, and what they mean in practice.

## At a glance

| | |
|---|---|
| Chips | Realtek **RTL2832U** (USB demodulator / ADC) + Rafael Micro **R820T2** tuner |
| ADC | **8-bit** I/Q, ~7 ENOB → roughly 45-50 dB instantaneous dynamic range |
| Tuning range | ~24 MHz – 1766 MHz (tuner); **0.5 – 28.8 MHz via direct sampling (Q branch)** |
| Sample rates | 225 – 300 kS/s and 900 kS/s – 3.2 MS/s. **2.4 MS/s max for drop-free use**; 2.048 MS/s is a common safe choice |
| Raw format | Interleaved **unsigned** 8-bit I/Q (`cu8`), zero at 127.5 |
| Reference | 28.8 MHz **1 PPM TCXO** (ppm correction ≈ 0) |
| Bias tee | 4.5 V on the SMA center pin, software switchable |
| USB IDs | `0bda:2838` (also `0bda:2832` on generic sticks) |

In radiokit, these limits live in [`radiokit/device.py`](../src/radiokit/device.py):
`check_sample_rate` rejects invalid rates and `check_frequency` warns when you are out of range.

## Sample format

The dongle sends bytes `I0 Q0 I1 Q1 …`, each `0..255`. They become complex float with

```
x = (byte - 127.5) / 127.5        →   [-1, +1]
```

([`dsp.convert.cu8_to_cf32`](../src/radiokit/dsp/convert.py), implemented as a 256-entry lookup
table). The mapping is exactly reversible, so radiokit records `cu8` losslessly by default. That
is 2 bytes per sample (4.8 MB/s at 2.4 MS/s); `cf32` would be 4× larger.

## Sample rate vs. usable bandwidth

At sample rate *fs* you receive *fs* Hz of spectrum (complex sampling), from `-fs/2` to `+fs/2`
around the tuned frequency. The RTL2832U's internal filtering rolls off near the edges, so treat
roughly the **central 80-90%** as usable. The band scanner keeps only the central `--step` Hz of
each capture for this reason.

The RTL2832U cannot produce rates between 300 kS/s and 900 kS/s. Rates above 2.4 MS/s often lose
USB packets. Pick the lowest rate that covers your signal plus some margin: ~250 kHz for one FM
station, 1.024 MS/s for a few narrowband channels, 2.4 MS/s to see a whole band segment.

## Direct sampling (HF)

Below ~24 MHz the R820T2 cannot tune. The V3 has a second path: the HF signal is fed straight
into the RTL2832U's ADC **Q branch**, bypassing the tuner (`direct_sampling=2`, the `hf_direct`
preset, or `--direct-sampling 2`). The RTL2832U's own digital downconverter then does the tuning.

- Range ~500 kHz – 28.8 MHz. Above 14.4 MHz (half of 28.8 MHz) the spectrum is mirrored, and
  signals near 28.8 MHz alias.
- **Tuner gain does nothing** in this mode. Sensitivity is modest, and strong medium-wave/HF
  broadcast can overload the ADC. A long-wire antenna plus a low-pass filter (and/or an
  attenuator) works best.
- Recent rtl-sdr-blog drivers may switch to direct sampling automatically below 24 MHz.
  radiokit sets the mode explicitly, so behaviour doesn't depend on the driver version.

## Bias tee: read before enabling

The V3 can put **4.5 V DC on the antenna connector's center pin** to power an LNA or an active
antenna through the coax. RTL-SDR Blog rates it for roughly 180 mA.

- **Off by default** in radiokit. Enable it only with `--bias-tee`, `bias_tee=True` or a preset
  that you wrote.
- **Never** enable it when the antenna port sees a DC short. Many antennas are DC-shorted by
  design (some loops, folded dipoles, antennas with a shunt matching coil). Also never enable it
  into equipment that is not meant to receive DC (signal generators, spectrum analyzers, some
  splitters and filters), or into anything that already supplies DC on the coax.
- radiokit **switches the bias tee off when the source closes**, including on Ctrl+C and on
  errors. Otherwise the fork leaves it powered after the program exits. If a process is killed
  hard (`kill -9`, power loss), it may stay on: run `rtl_biast -b 0` to make sure.
- Needs the rtl-sdr-blog librtlsdr. With other builds radiokit refuses to proceed when the bias
  tee is requested, rather than silently ignoring the request.

## Gain strategy

The R820T2 has **29 discrete gain steps, 0 – 49.6 dB** (`radio devices` lists them). Requests
are rounded to the nearest step. `gain="auto"` enables the *tuner* AGC. That is fine for casual
listening, but the level changes under you, so use manual gain for measurements, scanning and
decoding. (The RTL2832U also has a separate digital AGC. radiokit leaves it off, because it
reduces dynamic range.)

With only 8 bits, the goal is to put the noise floor just above the ADC's own noise without
clipping on the strongest signal in the passband (including signals you aren't interested in):

1. Connect the antenna, pick a quiet part of the band, start around 30 dB:
   `radio spectrum --freq … --gain 30`.
2. Raise the gain until the **noise floor** rises by a few dB, then stop. More gain beyond that
   point adds no sensitivity, only overload risk.
3. Watch for **clipping** (`radio spectrum` reports the clipped-sample percentage), for
   spurious "ghost" signals that move when you change the gain (intermodulation), and for a
   raised floor across the whole span. If you see any of these, back off.
4. Near FM broadcast, pager or cellular transmitters, the best fix is a band-stop/band-pass
   filter in front of the dongle, not just less gain.

For weak signals, an **LNA at the antenna** (powered by the bias tee) improves the system noise
figure far more than tuner gain can, because it overcomes the coax loss.

## DC spike and offset tuning

Zero-IF receivers leak a little of the local oscillator and have small I/Q DC offsets. The
result is a spike at exactly the tuned frequency (0 Hz in baseband). radiokit offers two
remedies:

- **Avoid it (offset tuning):** `--lo-offset 250k` or `lo_offset_hz=`. The tuner is set
  250 kHz away and the stream is shifted back digitally with an NCO
  ([`dsp.mixer.Nco`](../src/radiokit/dsp/mixer.py)). Your signal stays centered, and the
  spike moves to +250 kHz, where the channel filter removes it. Recordings store the
  *wanted* frequency as `core:frequency` and the offset as `radiokit:lo_offset_hz`. This is
  the best choice for narrowband AM/OOK signals, where a DC blocker would also remove the
  carrier.
- **Remove it:** `--dc-block` / `dc_block=True` runs a high-pass DC blocker
  ([`dsp.dc.DcBlocker`](../src/radiokit/dsp/dc.py)). Fine for FM and wideband views.

The R820T2 does not support librtlsdr's hardware `offset_tuning` flag (that flag is for the
E4000 tuner only), which is why radiokit does this in software.

## Frequency accuracy

With a 1 PPM TCXO, the worst-case error is ~100 Hz at 100 MHz or ~1 kHz at 1 GHz. That is
negligible for FM and AM, but noticeable for SSB and very narrow digital modes. Calibrate
against a known carrier and pass `--ppm N` if you need to. radiokit does not send a ppm value
of 0, because librtlsdr returns an error when "changing" to the current value.

## Antenna tips

- The V3 kit's **telescopic dipole** gets you started. Each element should be 5% shorter than a quarter
  wavelength: `71.3 m / f[MHz]`. That is 71 cm for FM broadcast, 52 cm for 137 MHz, 49 cm for 146 MHz,
  44 cm for ships (162 MHz), 17.7 cm for weather balloons (403 MHz), 16 cm for 433 MHz and 6.5 cm for
  1090 MHz. The browser interface shows the length for whatever it receives.
- For 137 MHz satellites, a **V-dipole** (elements at 120°, horizontal) or a QFH works well.
- **Height and location beat gain.** Mount the antenna outdoors and away from electronics.
  Keep the coax short, or use low-loss coax: loss grows quickly at UHF/L-band (ADS-B).
- Laptop and USB-3 noise is real. A USB extension cable that keeps the dongle away from the
  computer helps, and ferrite chokes help too.
- At HF (direct sampling), use a long wire (10 m+) with a 9:1 unun, and keep it away from
  household noise sources.
