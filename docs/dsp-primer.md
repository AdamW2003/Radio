# A practical DSP primer for SDR

Just enough theory to read, use and extend the code. Each section links to the function
that implements it.

## 1. IQ: complex baseband

The tuner mixes the RF band down so that the frequency you tuned (the **center frequency**
*f_c*) lands at 0 Hz, then the ADC samples two channels: **I** (in-phase) and **Q**
(quadrature, 90° shifted). Together they form one complex sample `x = I + jQ`.

Why complex? A real signal can't distinguish +10 kHz from −10 kHz. Its spectrum is mirrored,
so a station 10 kHz above the dial and one 10 kHz below would land on top of each other. A
complex signal can: a component at baseband offset *f* means RF frequency *f_c + f*, and *f*
may be negative. Each sample is a little arrow, `A·e^{jφ}`:

- its **length** `|x|` is the amplitude (what AM carries),
- its **angle** `arg x` is the phase, and the *rate of change* of the angle is the frequency
  (what FM carries).

Dongle bytes → complex floats: [`dsp.convert.cu8_to_cf32`](../src/radiokit/dsp/convert.py).

## 2. Sample rate vs. bandwidth

With complex sampling at *fs* samples/s you see **fs Hz of spectrum**, from `f_c − fs/2` to
`f_c + fs/2`. (A real-valued ADC would need 2× the rate for the same bandwidth.) At 2.4 MS/s
the dongle shows 2.4 MHz at once, enough for several FM stations.

Anything outside ±fs/2 must be removed *before* sampling, or it **aliases** (folds back in as
a false signal). The dongle's hardware filters do that for the ADC. When we reduce the rate in
software (decimation, §5), our own filter must do it.

Levels are given in **dBFS** (dB relative to full scale): a complex sine with `|x| = 1` is
0 dBFS. See [`dsp.power.power_dbfs`](../src/radiokit/dsp/power.py).

## 3. Mixing: moving signals in frequency

Multiplying by a complex exponential shifts the whole spectrum:

```
y[n] = x[n] · e^{j2π·Δf·n/fs}        → every component moves by +Δf
```

To bring a station at +300 kHz to the center, multiply by `e^{−j2π·300k·n/fs}`. Because the
signal is complex, no mirror image is created. The oscillator's phase must continue from one
block to the next, or each block boundary produces a click. That's why
[`dsp.mixer.freq_shift`](../src/radiokit/dsp/mixer.py) takes and returns the phase, and
`Nco` stores it.

Offset tuning (avoiding the DC spike) is just this: tune the hardware 250 kHz away, then mix
back digitally ([`RtlSdrSource(lo_offset_hz=…)`](../src/radiokit/sources/rtlsdr.py)).

## 4. Filtering

A **low-pass FIR filter** keeps frequencies below a cutoff and removes the rest. It is a
weighted moving average: `y[n] = Σ h[k]·x[n−k]`. We design the weights (*taps*) with the
Kaiser window method ([`dsp.filters.design_lowpass`](../src/radiokit/dsp/filters.py)). You
specify a cutoff, a **transition width** (how quickly the filter goes from pass to stop) and
a **stopband attenuation**. The tap count grows with `fs / transition`, so sharp filters at
high sample rates are expensive. That is the main reason to decimate early.

Streaming FIR filters must remember the last `len(h)−1` input samples across blocks
([`FirFilter`](../src/radiokit/dsp/filters.py)). IIR filters (feedback) remember their state
vector `zi` ([`IirFilter`](../src/radiokit/dsp/filters.py)).

A **complex band-pass** (a low-pass whose taps are multiplied by `e^{j2π·f0·n/fs}`) can pass
+1 kHz while rejecting −1 kHz, which no real filter can do. That is the trick behind SSB
([`design_bandpass_complex`](../src/radiokit/dsp/filters.py)).

## 5. Decimation and resampling

Once a signal has been filtered to bandwidth *B*, you no longer need *fs* ≫ *B*. Keeping every
*M*-th sample (**decimation by M**) leaves all the information while cutting the work
downstream by *M*:

```
2.4 MS/s ──LPF ±100 kHz──► keep 1 in 10 ──► 240 kS/s   (one FM station)
```

The filter **must come first**: anything above the new Nyquist frequency (`fs/2M`) would alias
into the result. To reach awkward rates (256 kS/s → 48 kHz audio), resample by a rational
factor *L/M* (upsample by 3, filter, keep 1 in 16).

[`dsp.resample.Resampler`](../src/radiokit/dsp/resample.py) does both with a polyphase
filter (`scipy.signal.upfirdn` underneath), streaming and bit-exact across block boundaries.
[`Decimator`](../src/radiokit/dsp/resample.py) is the `L = 1` case.

## 6. Demodulation

All demodulators ([`demod/`](../src/radiokit/demod)) follow one pattern:

```
IQ ──► Channelizer (mix to 0 Hz, LPF to channel, decimate) ──► demodulate ──► resample to 48 kHz
```

Channelizing first matters because demodulators are **non-linear**: fed the whole 2.4 MHz band,
an FM discriminator would produce garbage from every other signal and all the noise.

- **FM**, a [quadrature discriminator](../src/radiokit/demod/fm.py): the frequency is the phase
  change between consecutive samples, `arg(x[n]·conj(x[n−1]))`. The amplitude cancels, so FM
  needs no AGC. Scaling by `fs/(2π·deviation)` gives audio in ±1 (deviation is 75 kHz for
  broadcast, 2.5–5 kHz for NBFM).
- **De-emphasis**: FM noise rises with audio frequency, so broadcasters boost the treble
  (pre-emphasis) and receivers cut it back with a one-pole low-pass of time constant τ. That
  is **50 µs** in most of the world and **75 µs** in the Americas and South Korea
  ([`DeEmphasis`](../src/radiokit/demod/fm.py)). Without it, stations sound harsh and hissy.
- **AM**, an [envelope detector](../src/radiokit/demod/am.py): `|x|` recovers
  `A·(1 + m·audio)`. AGC normalizes `A`, and a DC blocker removes the carrier's constant term.
- **SSB** ([ssb.py](../src/radiokit/demod/ssb.py)): a complex band-pass keeps +300…+2700 Hz
  (USB) or the mirror band (LSB). The real part of the result is the audio.

## 7. Spectra: FFT, windows, averaging

The FFT of *N* samples gives *N* frequency bins, each `fs/N` Hz wide (the **resolution
bandwidth**, RBW). Before the FFT each frame is multiplied by a **window**
([`dsp.window`](../src/radiokit/dsp/window.py)). Without one, the frame edges smear a
strong signal's energy across all bins (leakage) and hide weak neighbours.

A single FFT of noise is very jagged. **Welch averaging** (the mean of many overlapping
frames) smooths the noise floor without changing its level
([`dsp.spectrum.psd`](../src/radiokit/dsp/spectrum.py)). A **waterfall** stacks one averaged
spectrum per time step ([`spectrogram`](../src/radiokit/dsp/spectrum.py),
[`WaterfallBuilder`](../src/radiokit/dsp/spectrum.py)).

Bin levels depend on *N* for noise: doubling *N* halves each bin's width, so the per-bin noise
floor drops 3 dB, while a pure tone's level stays the same. That's why a bigger FFT "digs
weak carriers out of the noise". For SNR, integrate over the signal's bandwidth
([`snr_db`](../src/radiokit/dsp/power.py)).

## 8. Detecting signals

[`analysis.detect_signals`](../src/radiokit/analysis/detection.py) estimates the noise floor
as the **median** bin level, which is robust as long as signals occupy less than half the
span. It then reports contiguous runs of bins more than *threshold* dB above it. The
[scanner](../src/radiokit/analysis/scanner.py) does this across a sweep of captures,
keeping only the flat center of each and interpolating over the DC spike.

## 9. Things the 8-bit ADC forces on you

- **Dynamic range** is ~45–50 dB. Too much gain clips the ADC
  ([`clip_fraction`](../src/radiokit/dsp/power.py)) and creates false signals across the band;
  too little buries weak signals in quantization noise.
- **DC spike** at 0 Hz: remove it ([`DcBlocker`](../src/radiokit/dsp/dc.py)) or avoid it with
  offset tuning.
- **AGC** in software ([`dsp.agc.Agc`](../src/radiokit/dsp/agc.py)) levels AM and SSB audio. It
  attacks fast and decays slowly, so a sudden strong signal doesn't blast your ears.
