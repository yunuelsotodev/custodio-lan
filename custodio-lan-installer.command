#!/bin/bash
# custodio-lan installer for macOS
set -u

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR" || exit 1

PY_VERSION="3.14.11"
PY_PKG_URL="https://www.python.org/ftp/python/3.14.11/python-3.14.11-macos11.pkg"
PY_PKG_SHA256="ce89b7aaf6567e80fb08ff2e99626c5779ebf40cba81bcae477060a4b7eefbf9"
FRAMEWORK_PYTHON="/Library/Frameworks/Python.framework/Versions/3.14/bin/python3"
VENV_PY="$APP_DIR/.venv/bin/python"

pause_on_error() {
    echo ""
    echo "ERROR: $1"
    if [ -t 0 ]; then
        read -r -p "Press Enter to close..." _
    fi
    exit 1
}

python_ok() {
    [ -n "${1:-}" ] && [ -x "$1" ] && "$1" -c "import sys, tkinter; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >/dev/null 2>&1
}

echo "============================================"
echo "  custodio-lan installer (macOS)"
echo "============================================"
echo ""

if [ "$(uname -s)" != "Darwin" ]; then
    pause_on_error "This installer is for macOS only."
fi

PYTHON=""
for candidate in "$VENV_PY" "$FRAMEWORK_PYTHON" "$(command -v python3 2>/dev/null || true)"; do
    if python_ok "$candidate"; then
        PYTHON="$candidate"
        break
    fi
done

if [ -n "$PYTHON" ] && [ "$PYTHON" = "$VENV_PY" ]; then
    echo "Using existing virtual environment: .venv"
elif [ -n "$PYTHON" ]; then
    echo "Using existing Python: $PYTHON"
    if [ ! -x "$VENV_PY" ]; then
        echo "Creating virtual environment in .venv ..."
        "$PYTHON" -m venv .venv || pause_on_error "Could not create the virtual environment."
    fi
else
    echo "Python 3.11+ with Tkinter was not found on this Mac."
    echo "Downloading Python $PY_VERSION from python.org ..."
    PKG_DIR="$(mktemp -d -t custodio-lan-python)"
    PKG="$PKG_DIR/python-3.14.11-macos11.pkg"
    curl -fL --retry 3 --silent --show-error -o "$PKG" "$PY_PKG_URL" || pause_on_error "Could not download Python. Check your Internet connection."
    ACTUAL_SHA="$(shasum -a 256 "$PKG" | awk '{print $1}')"
    if [ "$ACTUAL_SHA" != "$PY_PKG_SHA256" ]; then
        pause_on_error "The downloaded Python installer failed SHA-256 verification."
    fi
    echo "Installing Python $PY_VERSION (macOS will ask for your administrator password) ..."
    sudo installer -pkg "$PKG" -target / || pause_on_error "Python could not be installed."
    PYTHON="$FRAMEWORK_PYTHON"
    if ! python_ok "$PYTHON"; then
        PYTHON="$(command -v python3.14 2>/dev/null || true)"
    fi
    if ! python_ok "$PYTHON"; then
        pause_on_error "Python was installed but python3 with Tkinter could not be found."
    fi
    if [ ! -x "$VENV_PY" ]; then
        echo "Creating virtual environment in .venv ..."
        "$PYTHON" -m venv .venv || pause_on_error "Could not create the virtual environment."
    fi
fi

if [ ! -x "$VENV_PY" ]; then
    pause_on_error "The virtual environment .venv is not available."
fi

echo "Installing dependencies ..."
"$VENV_PY" -m pip install --disable-pip-version-check \
    "pystray==0.19.5" \
    "Pillow==13.0.0" \
    "six==1.17.0" \
    "pyobjc-framework-Quartz==13.1" || pause_on_error "Dependency installation failed. Check your Internet connection."

echo ""
echo "Installation finished. Starting custodio-lan in the menu bar ..."
nohup "$VENV_PY" "$APP_DIR/custodio-lan.pyw" >/dev/null 2>&1 &
disown 2>/dev/null || true
echo "custodio-lan is running. Look for its icon in the macOS menu bar."
echo "To start it later, double-click custodio-lan.command in: $APP_DIR"
