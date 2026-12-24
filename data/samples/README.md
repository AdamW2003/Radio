# Sample recordings

| File | What it is | Origin |
|---|---|---|
| `fm_broadcast_synthetic.*`, `ism433_ook_synthetic.*` | FM station; 433 MHz OOK sensor (cu8 SigMF) | Made by `scripts/make_fixtures.py` |
| `sstv_robot36_wikipedia.wav` | An SSTV picture in Robot 36, as audio | [French Wikipedia logo in SSTV](https://commons.wikimedia.org/wiki/File:French_Wikipedia_logo_in_SSTV.flac) by Wizly-08, made with MMSSTV and released under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/). Converted to 8 kHz, 8 bit, mono |

The SSTV recording was made with other software, so it checks the decoder independently of
radiokit's own encoder. Try it: `radio decode sstv --file data/samples/sstv_robot36_wikipedia.wav -O output=out`.
