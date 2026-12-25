# Meteors by radio

When a meteor burns up, about 100 km high, it leaves a trail of electrons that reflects radio waves for a moment. A receiver that is tuned to
a distant transmitter below the horizon then hears a short echo, a *ping*. radiokit listens for these echoes and counts them.

**What it can't do.** One receiver can't tell where a meteor was, where it came from, how bright it was, or which shower it belongs to. It can only
count, and say what an echo probably was. Shower activity can be inferred from the counts, and from nothing else.

**Nothing here has been confirmed with real echoes yet.** All numbers below come from simulated signals. The
[checklist](dongle-checklist.md#12-meteors) says how to find out.

## Transmitters

`src/radiokit/config/meteors.toml` lists them, each with its source and the date it was checked. Add your own, in the same form, to
`~/.config/radiokit/meteors.toml`:

```toml
[mine]
name = "My beacon"
freq = "50.1M"
kind = "carrier"      # or "fm" for a broadcast station
latitude = 0.0        # optional: without a position nothing is calculated
longitude = 0.0
beam = [90, 270]      # optional: it only radiates between these azimuths
```

No steady beacon with a verifiable source was found in the Americas, Africa, Australia, New Zealand or most of Asia. There, a distant **FM broadcast
station** can take its place: a frequency on which you receive nothing, and on which a strong station 500 to 1500 km away transmits. This is less
reliable. A station's signal is spread over 200 kHz, so an echo must be about 16 dB stronger to be found. Its shift in frequency can't be measured,
so an aircraft can't be told from a trail, and at most places few frequencies are empty.

### Which one suits a place

`src/radiokit/meteors/geometry.py` calculates it from positions alone:

- Does the horizon hide the transmitter? Within 100 km hardly, and up to 300 km its signal is often heard weakly all the time.
- How large is the area above which both ends see a point 100 km high, at least 3° over the horizon? Both must be within about 1700 km for that.
- Which part of that lies in the transmitter's beam?

The ranking doesn't know how strong a transmitter is, or what your horizon looks like. The location is only used on your computer.

## From samples to echoes

1. The radio is tuned 60 kHz beside the carrier, at 256 kS/s, so its DC spike is far away. The band around the carrier is reduced to 16 kS/s.
2. Spectra of 64 ms, one every 16 ms, cover ±6 kHz in steps of 16 Hz. Each frequency is divided by a running estimate of its own noise (time constant
   15 s). A steady signal, such as an interference line or the transmitter itself, thereby becomes part of the noise. It may drift.
3. An echo starts where the mean of 1, 4, 8 or 16 spectra exceeds a high threshold, and is followed in frequency with a lower one, across fades of up to
   0.75 s.
4. When it is over, it is measured in the samples: start, length, greatest strength, shift, drift, bandwidth, and how it faded.
5. A click or lightning raises all frequencies at once, and is divided out. What still begins on many frequencies at the same moment is one burst of
   interference.
6. A signal that lasts longer than 150 s is there to stay, and becomes part of the noise.

**Strength** is the greatest strength over the noise in a bandwidth of 25 Hz.

For a broadcast station, the power in 100 kHz is watched instead, every 4 ms.

### How sensitive it is

The part of simulated echoes that is found, 300 for each number, with `uv run python scripts/meteor_detection.py`:

| Strength | 0.1 s | 0.2 s | 0.5 s | 2 s | 10 s |
|---|---|---|---|---|---|
| 6 dB | 0% | 8% | 59% | 89% | 91% |
| 8 dB | 6% | 49% | 100% | 100% | 100% |
| 10 dB | 42% | 96% | 100% | 100% | 100% |
| 13 dB | 98% | 100% | 100% | 100% | 100% |
| 16 dB | 100% | 100% | 100% | 100% | 100% |
| 20 dB | 100% | 100% | 100% | 100% | 100% |

In 40 hours of plain noise there were 12 false echoes: 0.3 per hour. The targets were 95% from 10 dB and 0.2 s on, and less than one false echo per hour.
Tests check both with fewer echoes. Real noise isn't plain, so there will be more.

It takes 2 to 4% of one processor core.

## What an echo probably was

This is inferred, and comes with its reason. The rules (`src/radiokit/meteors/classify.py`) use speeds, so they are the same for all transmitters.

| Type | Taken for it if |
|---|---|
| **Short trail** | shorter than 2 s, near the usual frequency |
| **Long trail** | 2 to 100 s, near the usual frequency, changing its speed by less than 100 m/s: trails drift with the wind |
| **Head echo** | the frequency rushes, faster than 2 km/s²: the meteor itself, often followed by its trail |
| Aircraft or satellite | at least 2 s long, and sliding steadily, or staying far from the usual frequency |
| Interference | on many frequencies at once, together with the whole band, or without an end |
| Unclear | everything else |

The first three count as **probable meteors**. The usual frequency is that of the transmitter, give or take 3 ppm. After eight trails it is their median, as a
dongle's frequency is never quite right.

Known limits:

- GRAVES sweeps its beam, so one long trail can be counted several times, as it comes and goes every few seconds.
- An aircraft whose path hardly changes in length looks like a long trail.
- Only satellites whose orbit radiokit knows (the space station and Meteor-M N2-3 and N2-4) can be named as the cause of an echo.
- Two trails on the same frequency at the same time are one.
- While the computer sleeps, nothing is received. Switch off its automatic sleep to listen for longer.
