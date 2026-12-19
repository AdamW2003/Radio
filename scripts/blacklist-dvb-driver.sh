#!/usr/bin/env bash
# Stop the Linux DVB-T TV driver from claiming the RTL2832U.
#
# The kernel binds dvb_usb_rtl28xxu (TV-tuner mode) to the dongle on plug-in; librtlsdr then
# fails with "usb_claim_interface error -6". Blacklisting the module (and the demod drivers it
# pulls in) leaves the device free for SDR use.
#
# Usage: scripts/blacklist-dvb-driver.sh            (uses sudo)
set -euo pipefail

CONF=/etc/modprobe.d/blacklist-rtl-sdr.conf
MODULES=(dvb_usb_rtl28xxu rtl2832_sdr rtl2832 rtl2830)

echo "Writing $CONF"
{
    echo "# Installed by radiokit: keep the DVB-T driver away from RTL-SDR dongles."
    for m in "${MODULES[@]}"; do echo "blacklist $m"; done
} | sudo tee "$CONF" >/dev/null

echo "Unloading modules that are currently loaded (if any)"
for m in "${MODULES[@]}"; do
    if lsmod | awk '{print $1}' | grep -qx "$m"; then
        sudo modprobe -r "$m" || echo "  could not unload $m (unplug the dongle and retry)"
    fi
done

# On some distributions the module is included in the initramfs; refresh it so the blacklist
# also applies during early boot.
if command -v update-initramfs >/dev/null; then
    echo "Refreshing initramfs (Debian/Ubuntu)"
    sudo update-initramfs -u
elif command -v dracut >/dev/null; then
    echo "Refreshing initramfs (dracut)"
    sudo dracut --force
fi
echo "Done. Unplug and replug the dongle."
