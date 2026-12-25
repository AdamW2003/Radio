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

## History

Everything that is heard with a dongle is kept in `~/.local/share/radiokit/meteors.sqlite3`: of each echo the time, what was measured, the
type and its reason, and separately when radiokit was listening. There are no pictures, no sound and no location in it
([clips](ui.md#meteors) are separate files, if you want them). **Nothing is ever deleted.** To
start again, move the file away while radiokit isn't running. Simulated echoes never get into it.

It takes about 0.15 to 0.25 kB per echo: with 50 echoes per hour, day and night, **60 to 110 MB per year**. A few echoes per hour need less than 10 MB.

- **An hour in which nobody listened is a gap, not a zero.** Starting, pauses for satellite passes, lost samples and a sleeping computer all count as
  not listening. After a power failure, the last 10 seconds can be missing.
- **Rates are corrected.** 5 echoes in 30 minutes are 10 per hour. With less than 15 minutes there is no rate.
- **Usual** is the median of the same hour on up to 30 earlier days, of those with at least 30 minutes of listening. It appears from 7 such days on, and the
  page says how many there are. It compares like with like, since morning and evening differ a lot.
- Hours are those of the clock on the wall. In the night in which the clocks go back, one hour has twice the time, and its rate is right. When they go
  forward, one is missing.
- Each transmitter has a history of its own. Another antenna, place or gain changes the numbers as well, and radiokit can't know that: write it down.

**CSV.** The *History* view saves two files: every echo with its measurements, and the hours with minutes listened, counts and rate. Times are in UTC. They
contain the transmitter's frequency, but no location and no name. Keep in mind that a frequency tells the region of the world.

## Showers

`src/radiokit/config/showers.toml` has 34 showers. **None of this is received**, and one receiver can't tell which shower an echo belongs to.

- **Sources.** The [IMO Meteor Shower Calendar 2027](https://www.imo.net/) (International Meteor Organization): of its working list the showers that usually
  reach a ZHR of 5 or that vary, and all daytime radio showers. It may be used with credit ([terms](https://www.imo.net/about/using-imo-data/)). The motion of
  the radiants is from the list of established showers of the [IAU Meteor Data Center](https://www.iaumeteordatacenter.org), updated December 23, 2026.
  *Meteor shower data provided by the International Astronomical Union (IAU) Meteor Data Center Shower Database.* What radiokit changed is written
  in the file. Neither organization endorses radiokit.
- **Dates** are kept as the longitude of the Sun (J2000.0), so they are right in every year. radiokit calculates the Sun by itself, to about
  0.005 degrees or 8 minutes. Peaks of 13 showers were compared with the calendars from 2020 to 2027.
- **Strength** (ZHR) is what somebody would see in an hour under a perfect sky with the radiant overhead. It isn't the number of echoes: radio
  receives much fainter meteors, but only from trails that lie the right way.
- **Best hours** are those in which the radiant is highest at your place, at three quarters of its greatest effect or more. Reflection also depends on
  the direction of the transmitter, which this leaves out: with the radiant almost overhead, there can even be a dip. Radiants that stay below 10
  degrees have no best hours.
- **Daily rhythm.** Meteors that belong to no shower come mostly from the direction in which the Earth flies. That is highest at about 6 in the morning
  by the Sun, everywhere, and lowest at about 18.
- **More than usual** means all of this: more probable meteors than in the same hours of nine of ten earlier days, at least a quarter more than the median,
  and more than chance explains. Only hours that were listened to on both days are compared, at least 6 of them, on at least 7 days.
  Active showers are then named as a possible reason, never as the reason. Interference, or another antenna or gain, does the same.

The list isn't updated by itself. The IMO publishes a new calendar every year; most values change little.

## Known limits

- GRAVES sweeps its beam, so one long trail can be counted several times, as it comes and goes every few seconds.
- An aircraft whose path hardly changes in length looks like a long trail.
- Only satellites whose orbit radiokit knows (the space station and Meteor-M N2-3 and N2-4) can be named as the cause of an echo.
- Two trails on the same frequency at the same time are one.
- While the computer sleeps, nothing is received. Switch off its automatic sleep to listen for longer.
