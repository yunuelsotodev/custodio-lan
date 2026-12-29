#!/bin/bash
# custodio-lan uninstaller for macOS
set -u

if [ -n "${1:-}" ]; then
    APP_DIR="$1"
    APP_PID="${2:-}"
else
    APP_DIR="$(cd "$(dirname "$0")" && pwd)"
    APP_PID=""
fi

finish() {
    local code="$1"
    if [ -t 0 ]; then
        read -r -p "Press Enter to close..." _
    fi
    exit "$code"
}

fail() {
    echo ""
    echo "ERROR: $1"
    finish 1
}

if [ -z "$APP_DIR" ] || [ "$APP_DIR" = "/" ] || [ "$APP_DIR" = "$HOME" ]; then
    fail "Invalid program folder: \"$APP_DIR\""
fi
if [ ! -f "$APP_DIR/custodio-lan.pyw" ] || [ ! -f "$APP_DIR/src/custodio_lan/__init__.py" ]; then
    fail "Program folder not recognized: \"$APP_DIR\""
fi

echo ""
echo "Removing custodio-lan..."
echo "  Program folder: $APP_DIR"
echo "  Preserved data:  $HOME/Library/Application Support/custodio-lan"
echo "  NAS backups are never touched."
echo ""

if [ -n "$APP_PID" ]; then
    echo "Waiting for custodio-lan to close..."
    i=0
    while kill -0 "$APP_PID" 2>/dev/null && [ "$i" -lt 150 ]; do
        sleep 0.2
        i=$((i + 1))
    done
fi

LABEL="com.custodiolan.app"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
if [ -f "$PLIST" ]; then
    rm -f -- "$PLIST"
fi

cd "$HOME" 2>/dev/null || cd /
rm -rf -- "$APP_DIR"
if [ -e "$APP_DIR" ]; then
    echo ""
    echo "WARNING: The program folder could not be removed completely:"
    echo "  $APP_DIR"
    echo "Close any program using it and remove the folder manually."
    rm -f -- "$0" 2>/dev/null || true
    finish 1
fi

echo ""
echo "custodio-lan was uninstalled."
echo "Preserved:"
echo "  $HOME/Library/Application Support/custodio-lan   (settings, history, logs)"
echo "  All backups stored on the NAS"
echo ""
rm -f -- "$0" 2>/dev/null || true
finish 0
