#!/bin/bash
# Start custodio-lan in the background on macOS.
set -u

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR" || exit 1

if [ ! -x ".venv/bin/python" ]; then
    echo "custodio-lan is not installed yet. Run custodio-lan-installer.command first."
    if [ -t 0 ]; then
        read -r -p "Press Enter to close..." _
    fi
    exit 1
fi

nohup ".venv/bin/python" "$APP_DIR/custodio-lan.pyw" >/dev/null 2>&1 &
disown 2>/dev/null || true
echo "custodio-lan started in the macOS menu bar."
