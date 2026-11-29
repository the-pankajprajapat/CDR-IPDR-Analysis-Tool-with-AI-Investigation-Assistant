"""Tower-dump analysis.

A tower dump lists every subscriber (A party) that used a cell/site during a time
window - typically requested for a crime scene. Investigative questions:

* Which numbers were present at the site (in the time window)?
* Which numbers appear in several dumps (several scenes / times)?
* Which numbers on site are linked to the case - suspects, CDR targets, contacts of
  targets, handsets (IMEI) already seen in CDRs, or who called a suspect from the site?
* Which handsets were used with more than one SIM?

Every result carries evidence references (file + row) like the rest of the engine.
Presence on a tower only places a phone in the coverage area of that cell; it is a
lead for verification, not proof of presence at a precise spot.
"""
from __future__ import annotations

from collections import Counter, defaultdict

import json
import re

from . import db, geo_pin
from . import normalize as N
from .analysis import Ctx, is_night

MAX_EV = 5


def fetch(case_id: int, start: str | None = None, end: str | None = None, file_ids: list[int] | None = None) -> list[dict]:
    sql, p = "SELECT * FROM tdump WHERE case_id=?", [case_id]
    if start:
        sql += " AND ts>=?"
        p.append(start)
    if end:
        sql += " AND ts<=?"
        p.append(end)
    if file_ids:
        sql += f" AND file_id IN ({','.join('?' * len(file_ids))})"
        p += list(file_ids)
    return db.query(sql + " ORDER BY ts, id", p)


def has_dumps(case_id: int) -> bool:
    return bool(db.query_one("SELECT 1 FROM tdump WHERE case_id=? LIMIT 1", (case_id,)))


def analyse(case_id: int, start: str | None = None, end: str | None = None, min_dumps: int = 2,
            limit: int = 300) -> dict:
    ctx = Ctx(case_id)
    rows = fetch(case_id, start, end)
    tower_addr = {t["cell_id"]: t for t in db.query("SELECT cell_id, address, lat, lon FROM towers WHERE case_id=?", (case_id,))}

    # ---------------------------------------------------------------- per dump file
    dumps: dict[int, dict] = {}
    per_num: dict[str, dict] = {}
    imei_nums: dict[str, dict] = defaultdict(lambda: {"numbers": set(), "ev": []})
    for r in rows:
        d = dumps.setdefault(r["file_id"], {"file_id": r["file_id"], "file": ctx.files.get(r["file_id"], "?"), "records": 0,
                                            "numbers": set(), "imeis": set(), "cells": Counter(), "addresses": Counter(),
                                            "first": r["ts"], "last": r["ts"]})
        d["records"] += 1
        d["numbers"].add(r["a_party"])
        if r["imei"]:
            d["imeis"].add(r["imei"])
        if r["cell_id"]:
            d["cells"][r["cell_id"]] += 1
        addr = r["address"] or (tower_addr.get(r["cell_id"]) or {}).get("address")
        if addr:
            d["addresses"][addr] += 1
        d["last"] = r["ts"]

        n = per_num.setdefault(r["a_party"], {"number": r["a_party"], "records": 0, "dumps": {}, "cells": set(),
                                              "imeis": set(), "first": r["ts"], "last": r["ts"], "night": 0,
                                              "b_parties": Counter()})
        n["records"] += 1
        n["last"] = r["ts"]
        n["night"] += 1 if is_night(r["ts"]) else 0
        if r["cell_id"]:
            n["cells"].add(r["cell_id"])
        if r["imei"]:
            n["imeis"].add(r["imei"])
            im = imei_nums[r["imei"]]
            if r["a_party"] not in im["numbers"] and len(im["ev"]) < MAX_EV:
                im["ev"].append(ctx.ev(r, "tdump"))
            im["numbers"].add(r["a_party"])
        if r["b_party"] and r["b_valid"]:
            n["b_parties"][r["b_party"]] += 1
        pd = n["dumps"].setdefault(r["file_id"], {"file_id": r["file_id"], "file": d["file"], "first": r["ts"], "last": r["ts"],
                                                  "records": 0, "ev": None})
        pd["records"] += 1
        pd["last"] = r["ts"]
        if pd["ev"] is None:
            pd["ev"] = ctx.ev(r, "tdump")

    dump_list = []
    finfo = {f["id"]: json.loads(f["report_json"] or "{}").get("file_info") or {}
             for f in db.query("SELECT id, report_json FROM files WHERE case_id=? AND kind='towerdump'", (case_id,))}
    for d in dumps.values():
        cells = d["cells"].most_common(5)
        address = d["addresses"].most_common(1)[0][0] if d["addresses"] else None
        site = _site_position(cells, tower_addr, address)
        fields = (finfo.get(d["file_id"]) or {}).get("fields") or {}
        dump_list.append({"file_id": d["file_id"], "file": d["file"], "records": d["records"], "unique_numbers": len(d["numbers"]),
                          "unique_imeis": len(d["imeis"]), "first": d["first"], "last": d["last"],
                          "cells": [c for c, _ in cells], "address": address or site.get("place"), **site,
                          "operator": fields.get("Operator"),
                          "requested": _period(fields.get("Requested period") or fields.get("Date Range"))})
    dump_list.sort(key=lambda x: x["first"])

    # ---------------------------------------------------------------- multi-dump presence
    multi = []
    for n in per_num.values():
        if len(n["dumps"]) >= min_dumps:
            multi.append(_num_out(ctx, n))
    multi.sort(key=lambda x: (-x["dump_count"], -x["records"]))

    # ---------------------------------------------------------------- links to the case
    targets = {r["target"] for r in db.query("SELECT DISTINCT target FROM cdr WHERE case_id=?", (case_id,))}
    contacts: dict[str, Counter] = defaultdict(Counter)
    for r in db.query("SELECT target, other, COUNT(*) c FROM cdr WHERE case_id=? AND other_valid=1 GROUP BY target, other", (case_id,)):
        contacts[r["other"]][r["target"]] = r["c"]
    cdr_imei: dict[str, set] = defaultdict(set)
    for r in db.query("SELECT DISTINCT imei, target FROM cdr WHERE case_id=? AND imei IS NOT NULL", (case_id,)):
        cdr_imei[r["imei"]].add(r["target"])
    key_numbers = set(ctx.suspects) | targets

    links = []
    for n in per_num.values():
        reasons = []
        num = n["number"]
        if num in ctx.suspects:
            reasons.append({"type": "suspect", "text": f"is suspect {ctx.short(num)}"})
        elif num in targets:
            reasons.append({"type": "target", "text": "is a CDR target of this case"})
        if num in contacts:
            c = contacts[num]
            reasons.append({"type": "contact", "text": "is a contact of " + ", ".join(f"{ctx.short(t)} ({k}×)" for t, k in c.most_common(3))})
        for im in n["imeis"]:
            if im in cdr_imei and not (cdr_imei[im] <= {num}):
                reasons.append({"type": "imei", "text": f"handset {im} also used by " + ", ".join(ctx.short(t) for t in cdr_imei[im] if t != num)})
        called = [b for b in n["b_parties"] if b in key_numbers]
        if called:
            reasons.append({"type": "called_key", "text": "communicated with " + ", ".join(f"{ctx.short(b)} ({n['b_parties'][b]}×)" for b in called) + " while on site"})
        called_c = [b for b in n["b_parties"] if b in contacts and b not in key_numbers]
        if called_c:
            reasons.append({"type": "called_contact", "text": "while on site communicated with " + ", ".join(
                f"{b} ({n['b_parties'][b]}×, a contact of " + ", ".join(ctx.short(t) for t, _ in contacts[b].most_common(3)) + ")"
                for b in sorted(called_c, key=lambda x: -len(contacts[x]))[:4])})
        if reasons:
            o = _num_out(ctx, n)
            o["reasons"] = reasons
            o["score"] = sum({"suspect": 5, "target": 4, "imei": 4, "called_key": 3, "called_contact": 2, "contact": 2}[x["type"]]
                             + (1 if x["type"] == "called_contact" and "," in x["text"].split("a contact of", 1)[-1] else 0) for x in reasons)
            links.append(o)
    links.sort(key=lambda x: (-x["score"], -x["dump_count"], -x["records"]))

    imei_multi = [{"imei": im, "numbers": sorted(v["numbers"]), "labels": [ctx.short(x) for x in sorted(v["numbers"])],
                   "evidence": v["ev"]} for im, v in imei_nums.items() if len(v["numbers"]) > 1]
    imei_multi.sort(key=lambda x: -len(x["numbers"]))

    note = None
    if not rows:
        note = "No tower-dump records in this case" + (" for the selected time window." if (start or end) else ".")
    elif len(dumps) < 2:
        note = "Only one tower dump is loaded - cross-dump (multi-location) analysis needs at least two dumps."
    return {
        "dumps": dump_list, "total_records": len(rows), "unique_numbers": len(per_num),
        "multi_dump": multi[:limit], "multi_dump_total": len(multi),
        "case_links": links[:limit], "case_links_total": len(links),
        "imei_multi_sim": imei_multi[:limit], "min_dumps": min_dumps, "window": [start, end], "note": note,
    }


def _period(v: str | None) -> str | None:
    """'24-Sep-2026 11:00:00 to 24-Sep-2026 14:00:00' / '2026-09-24 11:00:00 to ...' -> '2026-09-24 11:00 → 14:00'."""
    if not v:
        return None
    parts = re.split(r"\s+to\s+", str(v).strip(), maxsplit=1, flags=re.I)
    if len(parts) != 2:
        return v
    a, b = N.parse_datetime(parts[0]), N.parse_datetime(parts[1])
    if not a or not b:
        return v
    a, b = N.fmt_ts(a)[:16], N.fmt_ts(b)[:16]
    return f"{a} → {b[11:] if a[:10] == b[:10] else b}"


def _site_position(cells, tower_addr: dict, address: str | None) -> dict:
    """Map position of a dump site: exact from the cell coordinates, else approximate from the address PIN code."""
    for c, _ in cells:
        t = tower_addr.get(c)
        if t and t["lat"] is not None:
            near = geo_pin.nearest(t["lat"], t["lon"])
            return {"lat": t["lat"], "lon": t["lon"], "approx": 0,
                    "place": t["address"] or (f"{near[0]} (≈{near[1]} km, from cell GPS)" if near else f"{t['lat']:.5f}, {t['lon']:.5f}")}
    hit = geo_pin.locate(address)
    if hit:
        return {"lat": hit[0], "lon": hit[1], "approx": hit[2], "place": hit[3]}
    return {"lat": None, "lon": None, "approx": 0, "place": None}


def numbers_in_dumps(case_id: int, start: str | None = None, end: str | None = None, number: str | None = None) -> list[dict]:
    """Presence list (per number) - used by the records page / assistant."""
    ctx = Ctx(case_id)
    rows = fetch(case_id, start, end)
    agg: dict[str, dict] = {}
    for r in rows:
        if number and r["a_party"] != number:
            continue
        n = agg.setdefault(r["a_party"], {"number": r["a_party"], "records": 0, "dumps": {}, "cells": set(), "imeis": set(),
                                          "first": r["ts"], "last": r["ts"], "night": 0, "b_parties": Counter()})
        n["records"] += 1
        n["last"] = r["ts"]
        if r["cell_id"]:
            n["cells"].add(r["cell_id"])
        if r["imei"]:
            n["imeis"].add(r["imei"])
        pd = n["dumps"].setdefault(r["file_id"], {"file": ctx.files.get(r["file_id"], "?"), "first": r["ts"], "last": r["ts"],
                                                  "records": 0, "ev": None})
        pd["records"] += 1
        pd["last"] = r["ts"]
        if pd["ev"] is None:
            pd["ev"] = ctx.ev(r, "tdump")
    return sorted((_num_out(ctx, n) for n in agg.values()), key=lambda x: (-x["dump_count"], -x["records"]))


def _num_out(ctx: Ctx, n: dict) -> dict:
    return {
        "number": n["number"], "label": ctx.short(n["number"]), "is_suspect": n["number"] in ctx.suspects,
        "records": n["records"], "dump_count": len(n["dumps"]), "first": n["first"], "last": n["last"],
        "night": n.get("night", 0), "cells": sorted(n["cells"])[:10], "imeis": sorted(n["imeis"])[:5],
        "per_dump": [{"file_id": v.get("file_id"), "file": v["file"], "first": v["first"], "last": v["last"], "records": v["records"]}
                     for v in n["dumps"].values()],
        "evidence": [v["ev"] for v in n["dumps"].values() if v["ev"]][:MAX_EV],
    }
