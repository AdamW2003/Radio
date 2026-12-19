#!/usr/bin/env bash
# Install udev rules so non-root users can open RTL-SDR dongles (USB 0bda:2838 / 0bda:2832).
#
# - TAG+="uaccess" grants access to the user logged in at the seat (desktop sessions).
# - GROUP="plugdev" covers headless/SSH use: the script adds you to plugdev if it exists.
# The file is numbered < 73 so "uaccess" is processed before systemd's 73-seat-late.rules.
#
# Usage: scripts/install-udev-rules.sh            (uses sudo)
set -euo pipefail

RULES=/etc/udev/rules.d/60-rtl-sdr.rules
TMP=$(mktemp)
trap 'rm -f "$TMP"' EXIT

cat >"$TMP" <<'EOF'
# RTL2832U SDR dongles (RTL-SDR Blog V3/V4 and generic DVB-T sticks). Installed by radiokit.
SUBSYSTEM=="usb", ATTRS{idVendor}=="0bda", ATTRS{idProduct}=="2838", MODE="0660", GROUP="plugdev", TAG+="uaccess", SYMLINK+="rtl_sdr"
SUBSYSTEM=="usb", ATTRS{idVendor}=="0bda", ATTRS{idProduct}=="2832", MODE="0660", GROUP="plugdev", TAG+="uaccess"
EOF

echo "Installing $RULES"
sudo install -m 0644 "$TMP" "$RULES"
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=usb

if getent group plugdev >/dev/null; then
    if ! id -nG "$USER" | tr ' ' '\n' | grep -qx plugdev; then
        echo "Adding $USER to the plugdev group (log out and back in for it to take effect)"
        sudo usermod -aG plugdev "$USER"
    fi
else
    echo "Note: no 'plugdev' group on this system; access relies on the uaccess tag (desktop login)."
fi
echo "Done. Unplug and replug the dongle."
