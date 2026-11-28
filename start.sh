#!/usr/bin/env bash
# One-command local start: serves UI + API on http://localhost:8000
#   bash start.sh          use the pre-built UI in frontend/dist (no Node.js needed)
#   bash start.sh rebuild  rebuild the UI from frontend/src first (needs Node.js)
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT/backend"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --disable-pip-version-check -r requirements.txt
if [ "$1" = "rebuild" ] || [ ! -f "$ROOT/frontend/dist/index.html" ]; then
  cd "$ROOT/frontend"
  npm install
  npm run build
fi
cd "$ROOT/backend"
echo; echo "  Open http://localhost:8000 in your browser (Ctrl+C to stop)"; echo
exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
