"""Offline, approximate placement of cell sites from the address text in a CDR.

Many operator / LEA CDR exports give the tower *address* (with a 6-digit PIN code) but no
latitude/longitude. Without a cell-site reference list nothing could be shown on a map, so we
estimate a position from the bundled India PIN-code table:

* precision 1 ("locality"): a post-office name of that PIN appears in the address
  (e.g. "... Sanganer, Jaipur 302029" -> Sanganer Bazar post office)
* precision 2 ("pin"): centre of the PIN-code area

These positions are deliberately labelled *approximate* everywhere in the UI, reports and
assistant answers. A cell-site list with real coordinates always replaces them.
"""
from __future__ import annotations

import gzip
import os
import re
import threading
from functools import lru_cache

_PATH = os.path.join(os.path.dirname(__file__), "geodata", "in_pincodes.tsv.gz")
_PIN_RE = re.compile(r"(?<!\d)([1-8]\d{2})\s?(\d{3})(?!\d)")
_lock = threading.RLock()  # re-entrant: _offices_grid() calls _load() while holding it
_table: dict[str, tuple] | None = None

LOCALITY, PIN = 1, 2
PRECISION_LABEL = {0: "exact", LOCALITY: "approx. (locality)", PIN: "approx. (PIN-code area)"}


def _load() -> dict[str, tuple]:
    global _table
    if _table is None:
        with _lock:
            if _table is None:
                t: dict[str, tuple] = {}
                if os.path.exists(_PATH):
                    with gzip.open(_PATH, "rt", encoding="utf-8") as f:
                        for line in f:
                            if line.startswith("#"):
                                continue
                            parts = line.rstrip("\n").split("\t")
                            if len(parts) < 5:
                                continue
                            offices = []
                            for o in (parts[5].split(";") if len(parts) > 5 and parts[5] else []):
                                try:
                                    n, la, lo = o.rsplit(":", 2)
                                    offices.append((n.lower(), float(la), float(lo), n))
                                except ValueError:
                                    continue
                            t[parts[0]] = (float(parts[1]), float(parts[2]), parts[3], parts[4], offices)
                _table = t
    return _table


def _words(s: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", s.lower()).strip() + " "


@lru_cache(maxsize=20000)
def locate(address: str | None):
    """Return (lat, lon, precision, area_label) for an address, or None if no PIN code is known."""
    if not address:
        return None
    pins = ["".join(m) for m in _PIN_RE.findall(address)]
    if not pins:
        return None
    table = _load()
    for pin in reversed(pins):  # the PIN code is normally at the end of the address
        row = table.get(pin)
        if not row:
            continue
        lat, lon, district, state, offices = row
        text = _words(address)
        best = None
        for low, la, lo, name in offices:
            w = _words(low).strip()
            if len(w) < 4:
                continue
            first = w.split()[0]
            if f" {w} " in text:
                score = len(w) + 100  # full post-office name present
            elif len(first) >= 5 and f" {first} " in text and first not in ("jaipur", district.lower()):
                score = len(first)  # leading word of the office name present (e.g. "Sanganer")
            else:
                continue
            if not best or score > best[0]:
                best = (score, la, lo, name)
        if best:
            office = re.sub(r"\s+[BSH]\.?O\.?$", "", re.sub(r"\s*\(.*?\)", "", best[3])).strip()
            return best[1], best[2], LOCALITY, f"near {office} PO, {district} {pin}"
        return lat, lon, PIN, f"PIN {pin} area, {district}, {state}"
    return None


def available() -> bool:
    return os.path.exists(_PATH)


_grid: dict | None = None


def _offices_grid() -> dict:
    """0.1° grid of all post offices, for nearest-place lookups."""
    global _grid
    if _grid is None:
        with _lock:
            if _grid is None:
                g: dict = {}
                for pin, (_la, _lo, district, _state, offices) in _load().items():
                    for _low, la, lo, name in offices:
                        g.setdefault((int(la * 10), int(lo * 10)), []).append((la, lo, name, district, pin))
                _grid = g
    return _grid


@lru_cache(maxsize=5000)
def nearest(lat: float, lon: float):
    """Nearest post office to a coordinate -> (label, km) or None. Used to name towers that only have GPS."""
    import math
    if lat is None or lon is None:
        return None
    g = _offices_grid()
    ci, cj = int(lat * 10), int(lon * 10)
    best = None
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            for la, lo, name, district, pin in g.get((ci + di, cj + dj), ()):
                d = 6371 * 2 * math.asin(math.sqrt(math.sin(math.radians(la - lat) / 2) ** 2 + math.cos(math.radians(lat))
                                                   * math.cos(math.radians(la)) * math.sin(math.radians(lo - lon) / 2) ** 2))
                if best is None or d < best[0]:
                    best = (d, name, district, pin)
    if not best:
        return None
    office = re.sub(r"\s+[BSH]\.?O\.?$", "", re.sub(r"\s*\(.*?\)", "", best[1])).strip()
    return f"near {office}, {district} {best[3]}", round(best[0], 1)
