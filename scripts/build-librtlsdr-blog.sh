#!/usr/bin/env bash
# Build and install the RTL-SDR Blog fork of librtlsdr (better V3/V4 support, bias-tee control).
#
#   https://github.com/rtlsdrblog/rtl-sdr-blog
#
# Installs to /usr/local (library, rtl_* tools, udev rules). Distribution packages named
# librtlsdr* can shadow it; pass --purge-distro to remove them first (this may also remove
# packages that depend on them, e.g. gqrx; reinstall those afterwards).
#
# Usage: scripts/build-librtlsdr-blog.sh [--purge-distro] [--prefix /usr/local]
set -euo pipefail

PURGE=0
PREFIX=/usr/local
REPO=https://github.com/rtlsdrblog/rtl-sdr-blog
while [[ $# -gt 0 ]]; do
    case "$1" in
        --purge-distro) PURGE=1 ;;
        --prefix) PREFIX="$2"; shift ;;
        -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
        *) echo "unknown option $1" >&2; exit 2 ;;
    esac
    shift
done

echo "==> Installing build dependencies"
if command -v apt-get >/dev/null; then
    sudo apt-get update
    sudo apt-get install -y git cmake build-essential pkg-config libusb-1.0-0-dev
    if dpkg -l 'librtlsdr*' 2>/dev/null | grep -q '^ii'; then
        if [[ $PURGE == 1 ]]; then
            echo "==> Removing distribution librtlsdr packages"
            sudo apt-get purge -y '^librtlsdr' || true
        else
            echo "!!  A distribution librtlsdr package is installed and may shadow the fork."
            echo "    Re-run with --purge-distro to remove it, or check \`radio doctor\` afterwards."
        fi
    fi
elif command -v dnf >/dev/null; then
    sudo dnf install -y git cmake gcc gcc-c++ make pkgconf-pkg-config libusb1-devel
    if [[ $PURGE == 1 ]]; then sudo dnf remove -y rtl-sdr rtl-sdr-devel || true; fi
elif command -v pacman >/dev/null; then
    sudo pacman -S --needed --noconfirm git cmake base-devel libusb
    if [[ $PURGE == 1 ]]; then sudo pacman -Rns --noconfirm rtl-sdr || true; fi
else
    echo "Unknown package manager: install git, cmake, a C compiler and libusb-1.0 headers." >&2
fi

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
echo "==> Cloning $REPO into $WORK"
git clone --depth 1 "$REPO" "$WORK/rtl-sdr-blog"

echo "==> Building"
cmake -S "$WORK/rtl-sdr-blog" -B "$WORK/build" \
    -DCMAKE_INSTALL_PREFIX="$PREFIX" \
    -DINSTALL_UDEV_RULES=ON \
    -DDETACH_KERNEL_DRIVER=ON
cmake --build "$WORK/build" -j"$(nproc)"

echo "==> Installing to $PREFIX"
sudo cmake --install "$WORK/build"
# Make sure the dynamic linker knows about $PREFIX/lib (not default on every distro).
if [[ ! -f /etc/ld.so.conf.d/radiokit-rtlsdr.conf ]] && ! ldconfig -p | grep -q "$PREFIX/lib"; then
    echo "$PREFIX/lib" | sudo tee /etc/ld.so.conf.d/radiokit-rtlsdr.conf >/dev/null
    echo "$PREFIX/lib64" | sudo tee -a /etc/ld.so.conf.d/radiokit-rtlsdr.conf >/dev/null
fi
sudo ldconfig
sudo udevadm control --reload-rules || true

echo "==> Installed:"
ldconfig -p | grep librtlsdr || echo "  (librtlsdr not in ldconfig cache?)"
command -v rtl_test && echo "Now run: rtl_test -t   (then: uv run radio doctor)"
