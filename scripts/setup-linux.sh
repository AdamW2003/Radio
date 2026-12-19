#!/usr/bin/env bash
# One-shot Linux setup for an RTL-SDR Blog V3:
#   1. blacklist the DVB-T kernel driver
#   2. install udev rules for non-root access
#   3. build + install the rtl-sdr-blog librtlsdr (skip with --no-build)
#   4. install the Python environment with uv
#
# Usage: scripts/setup-linux.sh [--no-build] [--purge-distro]
set -euo pipefail
cd "$(dirname "$0")/.."

BUILD=1
EXTRA=()
for arg in "$@"; do
    case "$arg" in
        --no-build) BUILD=0 ;;
        --purge-distro) EXTRA+=(--purge-distro) ;;
        -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
        *) echo "unknown option $arg" >&2; exit 2 ;;
    esac
done

scripts/blacklist-dvb-driver.sh
scripts/install-udev-rules.sh
if [[ $BUILD == 1 ]]; then
    scripts/build-librtlsdr-blog.sh ${EXTRA[@]+"${EXTRA[@]}"}
fi

if ! command -v uv >/dev/null; then
    echo "==> Installing uv (https://docs.astral.sh/uv/)"
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
fi
uv sync

if command -v apt-get >/dev/null && ! ldconfig -p | grep -q libportaudio; then
    echo "==> Installing PortAudio for audio output"
    sudo apt-get install -y libportaudio2
fi

echo
echo "Setup complete. Unplug/replug the dongle, then:"
echo "  uv run radio doctor"
echo "  uv run radio devices"
