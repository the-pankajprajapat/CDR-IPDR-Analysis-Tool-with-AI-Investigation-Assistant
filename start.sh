#!/usr/bin/env bash
# One-command local start: builds the UI and serves UI + API on http://localhost:8000
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT/backend"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
cd "$ROOT/frontend"
[ -d node_modules ] || npm install
npm run build
cd "$ROOT/backend"
echo; echo "  Open http://localhost:8000 in your browser (Ctrl+C to stop)"; echo
exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
