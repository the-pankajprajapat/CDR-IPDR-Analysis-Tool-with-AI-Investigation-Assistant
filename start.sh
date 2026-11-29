#!/usr/bin/env bash
# One-command local start (Linux / macOS / Kali): serves UI + API on http://localhost:8000
#   bash start.sh          use the pre-built UI in frontend/dist (no Node.js needed)
#   bash start.sh rebuild  rebuild the UI from frontend/src first (needs Node.js)
# Environment: PORT (default 8000), HOST (default 127.0.0.1; use 0.0.0.0 to allow other devices)
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"
PY="${PYTHON:-python3}"
PORT="${PORT:-8000}"
HOST="${HOST:-127.0.0.1}"

echo "=========================================================="
echo "  CDR / IPDR Analysis Tool - starter"
echo "=========================================================="

if ! command -v "$PY" >/dev/null 2>&1; then
  echo "[ERROR] python3 not found. Install it:  sudo apt update && sudo apt install -y python3 python3-venv python3-pip"
  exit 1
fi
echo "Using $("$PY" --version 2>&1)"

cd "$ROOT/backend"
# A half-created .venv (e.g. when python3-venv was missing) is removed and rebuilt.
if [ ! -x .venv/bin/python ] || ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
  rm -rf .venv
  echo "[1/3] Creating Python environment..."
  if ! "$PY" -m venv .venv >/dev/null 2>&1 || ! .venv/bin/python -m pip --version >/dev/null 2>&1; then
    rm -rf .venv
    PYVER="$("$PY" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
    echo "[ERROR] Could not create a Python virtual environment."
    echo "        On Kali / Debian / Ubuntu install the venv module, then run this script again:"
    echo "          sudo apt update && sudo apt install -y python3-venv python${PYVER}-venv"
    exit 1
  fi
fi
echo "[2/3] Installing Python packages (first run can take 3-5 minutes)..."
.venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt

if [ "$1" = "rebuild" ] || [ ! -f "$ROOT/frontend/dist/index.html" ]; then
  command -v npm >/dev/null 2>&1 || { echo "[ERROR] Node.js/npm is needed to rebuild the UI:  sudo apt install -y nodejs npm"; exit 1; }
  echo "Building the web interface..."
  cd "$ROOT/frontend" && npm install && npm run build
fi

# First run: offer to store a MapTiler map key in .env (ignored by git). Press Enter to skip.
if [ ! -f "$ROOT/.env" ] && [ -t 0 ]; then
  echo
  echo "Optional: paste your MapTiler API key for nicer maps (or just press Enter to skip;"
  echo "you can also add it later under Admin -> Settings):"
  read -r MT_KEY || MT_KEY=""
  MT_KEY="$(printf '%s' "$MT_KEY" | tr -cd 'A-Za-z0-9_-')"
  cp "$ROOT/.env.example" "$ROOT/.env"
  if [ -n "$MT_KEY" ]; then
    sed -i "s|^MAPTILER_KEY=.*|MAPTILER_KEY=$MT_KEY|" "$ROOT/.env"
    echo "Saved to .env"
  fi
fi

cd "$ROOT/backend"
echo
echo "=========================================================="
echo "  [3/3] Starting...  open  http://localhost:${PORT}  in your browser"
echo "  Keep this terminal open. Press Ctrl+C to stop."
echo "=========================================================="
echo
# Open the browser automatically when a desktop session is available
if [ -n "$DISPLAY$WAYLAND_DISPLAY" ] && command -v xdg-open >/dev/null 2>&1; then
  ( sleep 4; xdg-open "http://localhost:${PORT}" >/dev/null 2>&1 || true ) &
fi
exec .venv/bin/python -m uvicorn app.main:app --host "$HOST" --port "$PORT"
