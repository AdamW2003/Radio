# Linux setup for the RTL-SDR Blog V3

Three things must be true before any SDR software can use the dongle:

1. The kernel's **DVB-T TV driver** must not claim it.
2. Your user must have **permission** to open the USB device (udev rules).
3. **librtlsdr** must be installed. The RTL-SDR Blog fork is recommended.

The quick way (Debian/Ubuntu/Fedora/Arch) does all three:

```bash
scripts/setup-linux.sh            # blacklist driver, udev rules, build librtlsdr, uv sync
# unplug and replug the dongle (and log out/in if you were added to 'plugdev')
uv run radio doctor               # every line should be ✓
uv run radio devices
```

The rest of this page explains each step and how to fix the usual errors.

---

## 1. Blacklist the DVB-T driver

On plug-in, Linux binds `dvb_usb_rtl28xxu` to the RTL2832U as a TV tuner. librtlsdr then fails
with `usb_claim_interface error -6`.

```bash
scripts/blacklist-dvb-driver.sh
```

This writes `/etc/modprobe.d/blacklist-rtl-sdr.conf`:

```
blacklist dvb_usb_rtl28xxu
blacklist rtl2832_sdr
blacklist rtl2832
blacklist rtl2830
```

It then unloads the modules and refreshes the initramfs (`update-initramfs -u` or
`dracut --force`). To unload them by hand for the current session only:

```bash
sudo modprobe -r dvb_usb_rtl28xxu rtl2832_sdr rtl2832
```

Check with `lsmod | grep rtl`. Nothing DVB-related should be listed.

> The rtl-sdr-blog build below also enables `DETACH_KERNEL_DRIVER`, so librtlsdr detaches the
> driver itself when it opens the device. Blacklisting is still recommended because it is
> simpler and works with every program.

## 2. udev rules (non-root access)

```bash
scripts/install-udev-rules.sh
```

This installs `/etc/udev/rules.d/60-rtl-sdr.rules` for USB IDs `0bda:2838` and `0bda:2832`:

- `TAG+="uaccess"` gives the logged-in desktop user access.
- `GROUP="plugdev", MODE="0660"` gives members of `plugdev` access (headless or SSH use). The
  script adds you to `plugdev` if that group exists. **Log out and back in** afterwards.

Replug the dongle. `ls -l /dev/bus/usb/*/*` should show the device with group `plugdev`
(or an ACL `+` for your user).

## 3. Install the rtl-sdr-blog librtlsdr

Why the fork rather than the distro package:

- It has **software bias-tee control** (`rtlsdr_set_bias_tee`, `rtl_biast`). pyrtlsdr requires
  this symbol: with an old librtlsdr, `import rtlsdr` fails with an `AttributeError`, which
  radiokit reports as "librtlsdr is too old".
- It has V3-specific fixes: better direct-sampling (HF) handling, and improved R820T2 tuning.
  It also supports the V4 if you upgrade later.

```bash
scripts/build-librtlsdr-blog.sh                 # build + install to /usr/local
scripts/build-librtlsdr-blog.sh --purge-distro  # ...and remove distro librtlsdr packages first
```

The script installs the build dependencies (git, cmake, compiler, libusb-1.0 headers). It
then clones https://github.com/rtlsdrblog/rtl-sdr-blog, builds with
`-DINSTALL_UDEV_RULES=ON -DDETACH_KERNEL_DRIVER=ON`, installs, and runs `ldconfig`.

Manual equivalent:

```bash
sudo apt install git cmake build-essential pkg-config libusb-1.0-0-dev
git clone https://github.com/rtlsdrblog/rtl-sdr-blog
cd rtl-sdr-blog && mkdir build && cd build
cmake .. -DINSTALL_UDEV_RULES=ON -DDETACH_KERNEL_DRIVER=ON
make -j"$(nproc)" && sudo make install && sudo ldconfig
```

If a distro package (`librtlsdr0`, `librtlsdr2`, `rtl-sdr`) is also installed, the dynamic
linker may pick the wrong one. Check with `ldconfig -p | grep rtlsdr`. The library under
`/usr/local/lib` should be the one listed.

For audio output, also install PortAudio: `sudo apt install libportaudio2`.

## 4. Verify

```bash
rtl_test -t
```

Expected output (abridged):

```
Found 1 device(s):
  0:  RTLSDRBlog, Blog V3, SN: 00000001
Using device 0: Generic RTL2832U OEM
Found Rafael Micro R820T tuner
Supported gain values (29): 0.0 0.9 1.4 2.7 3.7 7.7 8.7 12.5 14.4 15.7 16.6 19.7 20.7 22.9 ...
[R82XX] PLL not locked!            <- harmless here: -t tunes to a test frequency
No E4000 tuner found, aborting.    <- expected: it's an R820T2, not an E4000
```

Test for dropped samples at your intended rate (let it run 30 s or more, then press Ctrl+C):

```bash
rtl_test -s 2400000
# "lost at least N bytes" lines mean USB drops: see below
```

Then from this repo:

```bash
uv run radio doctor
uv run radio devices
uv run pytest --hardware -m hardware     # real-hardware tests
```

The first time, continue with [dongle-checklist.md](dongle-checklist.md).

---

## Common errors

| Symptom | Cause | Fix |
|---|---|---|
| `usb_claim_interface error -6` / "Kernel driver is active" / `LIBUSB_ERROR_BUSY` | DVB-T driver claimed the device, or another program (gqrx, SDR++, rtl_tcp, a second `radio`) has it open | `scripts/blacklist-dvb-driver.sh`, or `sudo modprobe -r dvb_usb_rtl28xxu`; replug. Close other SDR programs. |
| `LIBUSB_ERROR_ACCESS` (-3), "Failed to open rtlsdr device" (works with sudo) | No permission | `scripts/install-udev-rules.sh`, replug, log out/in |
| `librtlsdr not found` (ImportError) | Library not installed or not in the linker cache | Install (above); `sudo ldconfig`; check `ldconfig -p \| grep rtlsdr`. If it lives somewhere unusual, set `LD_LIBRARY_PATH`. |
| "librtlsdr is too old" (AttributeError `rtlsdr_set_bias_tee`) | Old distro librtlsdr | Install the rtl-sdr-blog fork (`--purge-distro`) |
| `[R82XX] PLL not locked!` during reception | Tuned outside the R820T2's ~24-1766 MHz range | Stay in range. For HF (< 24 MHz) use `--direct-sampling 2` (preset `hf_direct`). Harmless during `rtl_test -t`. |
| `lost at least N bytes` (rtl_test) or `dropped N samples` (radiokit) | USB bandwidth/latency or CPU: busy hub, long cable, USB 3 port quirks, slow disk, overloaded CPU | Use ≤ 2.4 MS/s, or 2.048 / 1.024 MS/s. Plug directly into the computer, try a USB 2.0 port or a powered hub. Record `cu8` rather than `cf32` (4× less disk I/O). Close CPU-heavy programs. radiokit annotates every gap in the SigMF metadata. |
| `no RTL-SDR found` | Not enumerated | `lsusb \| grep -i -E '0bda:283[28]'`. Try another cable or port. Check `dmesg -w` while plugging in. |
| `TimeoutError: no samples from the RTL-SDR` | Device hung or unplugged mid-stream, or insufficient USB power | Replug; avoid unpowered hubs |
| Audio: `audio output needs PortAudio` | PortAudio missing | `sudo apt install libportaudio2`, or write a WAV with `-o file.wav` |
| Strong signals everywhere, "ghost" stations | Overload (gain too high) or the DVB driver's default settings | Lower `--gain`. See [rtl-sdr-v3-notes.md](rtl-sdr-v3-notes.md#gain-strategy). |

### Virtual machines and containers

- **Docker:** pass the device through (`--device /dev/bus/usb`). The *host* still needs the DVB
  driver blacklisted.
- **WSL2:** attach the dongle with `usbipd` first. Expect lower reliable sample rates.
