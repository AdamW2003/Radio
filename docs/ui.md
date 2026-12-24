# Browser interface (`radio ui`)

`radio ui` runs a small web server on your computer and opens a page with a live waterfall.

> **Status:** the waterfall, spectrum, source selection and center frequency work. Listening,
> gain control, recording, playback and SSTV are not implemented yet; use the other `radio`
> commands for those.

```bash
uv sync --extra ui            # or: pip install 'radiokit[ui]'
make ui                       # source checkout only; released packages include the page
uv run radio ui --simulate    # virtual radio
uv run radio ui               # choose the source in the browser
uv run radio ui -f 145.8M     # start the dongle right away
```

## Using it

- **Scroll** to zoom at the pointer, **drag** to pan, **0** for the full band. Hover to read
  frequency and level. Press **?** for all shortcuts.
- Frequencies are in MHz unless you add a unit: `100.1`, `7100k`, `433.92M`.
- **Auto range** keeps the noise near the bottom of the color scale. Moving *Floor* or
  *Ceiling* turns it off. Colors and range apply to the whole history, not just new rows.
- After retuning, older rows stay at their true frequencies. Parts that were not being received
  then are blank.
- The narrow line at the center frequency is the dongle's DC spike, not a signal. Presets with
  offset tuning place the hardware to one side of the frequency you want, away from the spike.
- FFT size, speed and tuning are shared by all open pages. Colors, range and averaging belong to
  each browser.

The top bar shows **Dropped samples** (lost between the dongle and radiokit, so missing for
everything) and **Rows/s**. *Behind* appears if this computer cannot process the signal in real
time; choose a lower sample rate.

## Who can connect

By default only this computer can. Requests from other websites are refused, even though they
run in the same browser: the server checks that the `Host` and `Origin` headers are its own.

`--host 0.0.0.0` opens it to your network. **There is no password**, so anyone who can reach the
port can control the radio. Browsers can then connect by IP address; to use a name as well, add
it with `--allow-host shack.local`.

## How it works

```mermaid
flowchart LR
    SRC["SampleSource"] --> ENG["Engine thread<br/>applies commands<br/>between blocks"]
    ENG -->|"bounded queue"| SPEC["Spectrum thread<br/>WaterfallBuilder → uint8 rows"]
    SPEC --> HUB["Hub"]
    HUB -->|"bounded, acknowledged"| WS["WebSocket<br/>one per browser"]
    WS --> TEX["Ring-buffer texture<br/>shader: placement, dB range, colors"]
```

- **The engine is the only reader of the source** and never waits for anything downstream.
  Blocks are about 14 ms. The dongle's USB queue holds 3 s.
- **Nothing is unbounded.** A slow spectrum thread skips old blocks; a slow browser skips old
  rows. Browsers acknowledge rows and at most 32 are in flight, so a slow one doesn't build up
  a delay in network buffers either.
- **Every block carries the frequency it was received at.** After a retune, blocks still in the
  USB queue are drawn at the old frequency, and no row mixes the two.
- **No digital offset tuning.** `lo_offset_hz` shifts a whole stream circularly, which would
  draw one edge of the band at the wrong frequency. The engine converts it into a hardware
  tuning offset instead (see `radiokit/server/config.py`).
- The message format is documented in `radiokit/server/protocol.py`.

## Working on the frontend

```bash
uv run radio ui --simulate --no-open    # terminal 1
cd frontend && npm install && npm run dev   # terminal 2: hot reload, forwards /ws
make check-ui                           # type check, unit tests, browser smoke test
```
