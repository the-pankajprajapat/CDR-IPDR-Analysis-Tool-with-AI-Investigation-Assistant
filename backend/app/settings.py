"""Runtime settings: optional `.env` file + admin-editable values stored in the database.

Secrets such as the MapTiler key are never committed to the repository. They come from
(highest priority first):
  1. environment variables (e.g. MAPTILER_KEY, CDR_LLM_URL ...)
  2. a `.env` file in the project root (ignored by git) - loaded at start-up
  3. values saved by an administrator under Admin -> Settings (database table app_settings)
"""
from __future__ import annotations

import os
import re

from . import db

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MAP_STYLES = {
    "base-v4": "MapTiler Base",
    "streets-v2": "MapTiler Streets",
    "basic-v2": "MapTiler Basic",
    "bright-v2": "MapTiler Bright",
    "topo-v2": "MapTiler Topo",
    "satellite": "MapTiler Satellite",
    "hybrid": "MapTiler Satellite + labels",
}
DEFAULT_STYLE = "base-v4"
KEY_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")


def load_dotenv(path: str | None = None) -> None:
    """Minimal KEY=VALUE reader (no extra dependency). Existing environment variables win."""
    path = path or os.path.join(ROOT, ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip().removeprefix("export ").strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v


def get(key: str) -> str | None:
    row = db.query_one("SELECT value FROM app_settings WHERE key=?", (key,))
    return row["value"] if row else None


def put(key: str, value: str | None, username: str) -> None:
    if value in (None, ""):
        db.execute("DELETE FROM app_settings WHERE key=?", (key,))
    else:
        db.execute("INSERT INTO app_settings (key, value, updated_by, updated_at) VALUES (?,?,?,datetime('now')) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_by=excluded.updated_by, "
                   "updated_at=excluded.updated_at", (key, value, username))


def map_config() -> dict:
    env_key = os.environ.get("MAPTILER_KEY", "").strip()
    db_key = (get("maptiler_key") or "").strip()
    key = env_key or db_key
    style = (os.environ.get("MAPTILER_STYLE") or get("maptiler_style") or DEFAULT_STYLE).strip()
    if style not in MAP_STYLES:
        style = DEFAULT_STYLE
    return {"provider": "maptiler" if key else "free", "maptiler_key": key or None, "style": style,
            "styles": MAP_STYLES, "source": "environment / .env" if env_key else ("admin settings" if db_key else None)}


def mask(key: str | None) -> str | None:
    return (key[:4] + "…" + key[-2:]) if key and len(key) > 8 else key
