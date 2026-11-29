"""Analytics over normalised CDR / IPDR records.

Every result carries evidence references (file, original row number, record id,
numbers, timestamps) so that findings can be verified against the source files.
"""
from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from . import db
from . import normalize as N

NIGHT_START, NIGHT_END = 22, 6  # 22:00 - 06:00


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def is_night(ts: str) -> bool:
    h = int(ts[11:13])
    return h >= NIGHT_START or h < NIGHT_END


def parse(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def mb(b) -> str:
    """Bytes as 'x.x MB'; '-' when the volume is not known (event-style IPDR: volume belongs to the whole session)."""
    if b is None:
        return "-"
    return f"{b / 1e9:.2f} GB" if b >= 1e9 else f"{b / 1e6:.1f} MB"


def fmt_dur(sec: int | None) -> str:
    if not sec:
        return "0s"
    h, rem = divmod(int(sec), 3600)
    m, s = divmod(rem, 60)
    return (f"{h}h " if h else "") + (f"{m}m " if m or h else "") + f"{s}s"


def suspects_map(case_id: int) -> dict[str, dict]:
    return {s["number"]: s for s in db.query("SELECT * FROM suspects WHERE case_id=?", (case_id,))}


def file_names(case_id: int) -> dict[int, str]:
    return {f["id"]: f["filename"] for f in db.query("SELECT id, filename FROM files WHERE case_id=?", (case_id,))}


class Ctx:
    """Per-request cache of case metadata."""

    def __init__(self, case_id: int):
        self.case_id = case_id
        self.suspects = suspects_map(case_id)
        self.files = file_names(case_id)

    def label(self, number: str) -> str:
        s = self.suspects.get(number)
        if s:
            return f"{s['label']} {s['name'] or ''}".strip() + f" ({number})"
        return number

    def short(self, number: str) -> str:
        s = self.suspects.get(number)
        return f"{s['label']} ({number})" if s else number

    def ev(self, r: dict, kind: str = "cdr") -> dict:
        if kind == "cdr":
            return {"kind": "cdr", "id": r["id"], "file": self.files.get(r["file_id"], "?"), "file_id": r["file_id"],
                    "row": r["row_no"], "target": r["target"], "other": r["other"], "ts": r["ts"],
                    "direction": r["direction"], "service": r["service"], "duration": r["duration"],
                    "cell": r.get("cell_first"), "imei": r.get("imei"), "imsi": r.get("imsi"),
                    "address": r.get("address")}
        if kind == "tdump":
            return {"kind": "tdump", "id": r["id"], "file": self.files.get(r["file_id"], "?"), "file_id": r["file_id"],
                    "row": r["row_no"], "target": r["a_party"], "other": r["b_party"], "ts": r["ts"],
                    "direction": r["direction"], "service": r["service"], "duration": r["duration"],
                    "cell": r.get("cell_id"), "imei": r.get("imei"), "imsi": r.get("imsi"), "address": r.get("address")}
        return {"kind": "ipdr", "id": r["id"], "file": self.files.get(r["file_id"], "?"), "file_id": r["file_id"],
                "row": r["row_no"], "msisdn": r["msisdn"], "ts": r["start_ts"], "end": r["end_ts"],
                "public_ip": r["public_ip"], "public_port": r["public_port"], "dest_ip": r["dest_ip"],
                "dest_port": r["dest_port"], "service": r["service"], "imei": r["imei"], "cell": r["cell_id"],
                "public_ip6": r.get("public_ip6"), "session_id": r.get("session_id"), "session_start": r.get("session_start"),
                "private_ip": r.get("private_ip"), "lat": r.get("lat"), "lon": r.get("lon")}


def fetch_cdr(case_id: int, target=None, other=None, start=None, end=None, tod=None, ids=None,
              service=None, direction=None, targets=None) -> list[dict]:
    sql, p = "SELECT * FROM cdr WHERE case_id=?", [case_id]
    if target:
        sql += " AND target=?"
        p.append(target)
    if targets:
        sql += f" AND target IN ({','.join('?' * len(targets))})"
        p += list(targets)
    if other:
        sql += " AND other=?"
        p.append(other)
    if start:
        sql += " AND ts>=?"
        p.append(start)
    if end:
        sql += " AND ts<=?"
        p.append(end)
    if service:
        sql += " AND service=?"
        p.append(service)
    if direction:
        sql += " AND direction=?"
        p.append(direction)
    if ids:
        sql += f" AND id IN ({','.join('?' * len(ids))})"
        p += list(ids)
    if tod:  # (HH:MM, HH:MM) time-of-day window, may wrap midnight
        a, b = tod
        if a <= b:
            sql += " AND substr(ts,12,5)>=? AND substr(ts,12,5)<=?"
        else:
            sql += " AND (substr(ts,12,5)>=? OR substr(ts,12,5)<=?)"
        p += [a, b]
    sql += " ORDER BY ts, id"
    return db.query(sql, p)


def targets(case_id: int) -> list[dict]:
    ctx = Ctx(case_id)
    rows = db.query("SELECT target, COUNT(*) n, MIN(ts) first, MAX(ts) last, GROUP_CONCAT(DISTINCT file_id) files "
                    "FROM cdr WHERE case_id=? GROUP BY target ORDER BY n DESC", (case_id,))
    out = []
    for r in rows:
        s = ctx.suspects.get(r["target"])
        out.append({"number": r["target"], "label": s["label"] if s else None, "name": s["name"] if s else None,
                    "display": ctx.label(r["target"]), "records": r["n"], "first": r["first"], "last": r["last"],
                    "files": [ctx.files.get(int(f)) for f in (r["files"] or "").split(",") if f]})
    return out


# ---------------------------------------------------------------------------
# Communication patterns
# ---------------------------------------------------------------------------
def target_summary(case_id: int, target: str, start=None, end=None) -> dict:
    recs = fetch_cdr(case_id, target=target, start=start, end=end)
    if not recs:
        return {"target": target, "records": 0}
    voice = [r for r in recs if r["service"] == "VOICE"]
    sms = [r for r in recs if r["service"] == "SMS"]
    inc = sum(1 for r in recs if r["direction"] == "IN")
    out = sum(1 for r in recs if r["direction"] == "OUT")
    night = [r for r in recs if is_night(r["ts"])]
    contacts = {r["other"] for r in recs}
    return {
        "target": target, "records": len(recs), "voice_calls": len(voice), "sms": len(sms),
        "total_duration": sum(r["duration"] or 0 for r in voice), "unique_contacts": len(contacts),
        "incoming": inc, "outgoing": out, "in_out_ratio": round(inc / out, 2) if out else None,
        "night_records": len(night), "night_pct": round(100 * len(night) / len(recs), 1),
        "first_ts": recs[0]["ts"], "last_ts": recs[-1]["ts"], "first_id": recs[0]["id"], "last_id": recs[-1]["id"],
        "imeis": sorted({r["imei"] for r in recs if r["imei"]}), "imsis": sorted({r["imsi"] for r in recs if r["imsi"]}),
        "cells": len({r["cell_first"] for r in recs if r["cell_first"]}),
        "days_active": len({r["ts"][:10] for r in recs}),
    }


def top_contacts(case_id: int, target: str | None = None, limit: int = 10, start=None, end=None, by="count",
                 tod=None, targets_filter=None) -> list[dict]:
    ctx = Ctx(case_id)
    recs = fetch_cdr(case_id, target=target, start=start, end=end, tod=tod, targets=targets_filter)
    n_targets = _contact_target_counts(case_id)
    agg: dict[tuple, dict] = {}
    for r in recs:
        key = (r["target"], r["other"])
        a = agg.get(key)
        if a is None:
            a = agg[key] = {"target": r["target"], "other": r["other"], "other_label": ctx.label(r["other"]),
                            "is_suspect": r["other"] in ctx.suspects, "standard": bool(r["other_valid"]),
                            "total": 0, "calls": 0, "sms": 0, "duration": 0, "incoming": 0, "outgoing": 0,
                            "night": 0, "first_ts": r["ts"], "last_ts": r["ts"], "ids": []}
        a["total"] += 1
        if r["service"] == "SMS":
            a["sms"] += 1
        else:
            a["calls"] += 1
            a["duration"] += r["duration"] or 0
        a["incoming"] += r["direction"] == "IN"
        a["outgoing"] += r["direction"] == "OUT"
        a["night"] += is_night(r["ts"])
        a["last_ts"] = r["ts"]
        a["ids"].append(r["id"])
    items = list(agg.values())
    for a in items:
        a["common_with"] = n_targets.get(a["other"], 1)
        a["first_id"], a["last_id"] = a["ids"][0], a["ids"][-1]
    key = {"count": lambda a: (a["total"], a["duration"]), "duration": lambda a: (a["duration"], a["total"]),
           "calls": lambda a: (a["calls"], a["duration"])}[by]
    items.sort(key=key, reverse=True)
    return items[:limit] if limit else items


def _contact_target_counts(case_id: int) -> dict[str, int]:
    rows = db.query("SELECT other, COUNT(DISTINCT target) n FROM cdr WHERE case_id=? GROUP BY other", (case_id,))
    return {r["other"]: r["n"] for r in rows}


def activity(case_id: int, target: str | None = None, start=None, end=None) -> dict:
    recs = fetch_cdr(case_id, target=target, start=start, end=end)
    hourly = [0] * 24
    daily: Counter = Counter()
    dirs = Counter()
    for r in recs:
        hourly[int(r["ts"][11:13])] += 1
        daily[r["ts"][:10]] += 1
        dirs[(r["service"] or "VOICE") + "_" + (r["direction"] or "UNK")] += 1
    return {"hourly": hourly, "daily": sorted(daily.items()), "breakdown": dict(dirs)}


def unusual_patterns(case_id: int, target: str) -> list[dict]:
    ctx = Ctx(case_id)
    recs = fetch_cdr(case_id, target=target)
    if not recs:
        return []
    out = []
    by_other: dict[str, list] = defaultdict(list)
    for r in recs:
        by_other[r["other"]].append(r)

    # 1. night-only contacts
    for o, rs in by_other.items():
        n = sum(is_night(r["ts"]) for r in rs)
        if len(rs) >= 3 and n / len(rs) >= 0.8:
            out.append({"type": "night_contact", "severity": "high" if len(rs) >= 6 else "medium", "number": o,
                        "title": f"Mostly night-time contact with {ctx.short(o)}",
                        "detail": f"{n} of {len(rs)} communications between 22:00 and 06:00.",
                        "evidence": [ctx.ev(r) for r in rs[:15]], "count": len(rs)})
    # 2. very short calls (missed-call / signalling)
    for o, rs in by_other.items():
        short = [r for r in rs if r["service"] == "VOICE" and r["duration"] is not None and r["duration"] <= 10]
        if len(short) >= 5:
            out.append({"type": "short_calls", "severity": "medium", "number": o,
                        "title": f"Repeated very short calls with {ctx.short(o)}",
                        "detail": f"{len(short)} voice calls of 10 seconds or less (possible signalling / missed-call codes).",
                        "evidence": [ctx.ev(r) for r in short[:15]], "count": len(short)})
    # 3. new high-frequency contacts in the latter part of the period
    t0, t1 = parse(recs[0]["ts"]), parse(recs[-1]["ts"])
    mid = t0 + (t1 - t0) * 0.5
    for o, rs in by_other.items():
        if len(rs) >= 5 and parse(rs[0]["ts"]) > mid and rs[0]["other_valid"]:
            out.append({"type": "new_contact", "severity": "medium", "number": o,
                        "title": f"New frequent contact {ctx.short(o)}",
                        "detail": f"First seen {rs[0]['ts']} (second half of the record period) and {len(rs)} communications since.",
                        "evidence": [ctx.ev(r) for r in rs[:15]], "count": len(rs)})
    # 4. daily volume spikes
    daily = Counter(r["ts"][:10] for r in recs)
    if len(daily) >= 5:
        vals = list(daily.values())
        mu, sd = statistics.mean(vals), statistics.pstdev(vals) or 1
        for d, c in sorted(daily.items()):
            if c > mu + 2 * sd:
                rs = [r for r in recs if r["ts"].startswith(d)]
                out.append({"type": "spike", "severity": "medium", "number": None,
                            "title": f"Activity spike on {d}",
                            "detail": f"{c} communications vs. daily average {mu:.1f}.",
                            "evidence": [ctx.ev(r) for r in rs[:15]], "count": c})
    # 5. unusual inactivity gaps (possible switch-off) - normal overnight rest is discounted
    for g in inactivity_gaps(recs, 4)[:3]:
        if g["overnight"] or not (g["after_night_activity"] or g["hours"] >= 8):
            continue
        a, b = g["before"], g["after"]
        out.append({"type": "gap", "severity": "high" if g["after_night_activity"] else "medium", "number": None,
                    "title": f"Inactivity gap of {g['hours']:.1f} h (possible switch-off)",
                    "detail": f"No records between {a['ts']} and {b['ts']}" +
                              (" - starts right after late-night activity." if g["after_night_activity"] else "."),
                    "evidence": [ctx.ev(a), ctx.ev(b)], "count": 2})
    # 6. one-off long calls
    for o, rs in by_other.items():
        if len(rs) == 1 and rs[0]["service"] == "VOICE" and (rs[0]["duration"] or 0) >= 1200:
            out.append({"type": "one_off_long", "severity": "low", "number": o,
                        "title": f"Single long call with {ctx.short(o)}",
                        "detail": f"Only contact, lasting {fmt_dur(rs[0]['duration'])}.",
                        "evidence": [ctx.ev(rs[0])], "count": 1})
    sev = {"high": 0, "medium": 1, "low": 2}
    out.sort(key=lambda x: (sev[x["severity"]], -x["count"]))
    return out


def inactivity_gaps(recs: list[dict], min_hours: float = 3) -> list[dict]:
    """Gaps between consecutive records, ranked so that unusual gaps come before normal overnight rest."""
    out = []
    for a, b in zip(recs, recs[1:]):
        g = (parse(b["ts"]) - parse(a["ts"])).total_seconds() / 3600
        if g < min_hours:
            continue
        h0, h1 = int(a["ts"][11:13]), int(b["ts"][11:13])
        overnight = (h0 >= 19 or h0 == 0) and 5 <= h1 <= 11 and g <= 15
        after_night = 0 <= h0 < 5
        score = g * (0.35 if overnight else 1.0) * (1.5 if after_night else 1.0)
        out.append({"hours": g, "before": a, "after": b, "overnight": overnight, "after_night_activity": after_night,
                    "score": score})
    out.sort(key=lambda x: -x["score"])
    return out


# ---------------------------------------------------------------------------
# Cross-suspect correlation
# ---------------------------------------------------------------------------
def common_numbers(case_id: int, selected: list[str] | None = None, min_targets: int = 2) -> dict:
    ctx = Ctx(case_id)
    all_t = [t["number"] for t in targets(case_id)]
    sel = [t for t in (selected or all_t) if t in all_t]
    missing = [t for t in (selected or []) if t not in all_t]
    if len(sel) < 2:
        return {"selected": sel, "missing": missing, "common": [], "links": []}
    min_targets = min(min_targets, len(sel))
    rows = db.query(
        f"SELECT other, target, COUNT(*) n, SUM(COALESCE(duration,0)) dur, MIN(ts) first, MAX(ts) last, "
        f"MIN(id) first_id, SUM(CASE WHEN CAST(substr(ts,12,2) AS INT)>=22 OR CAST(substr(ts,12,2) AS INT)<6 THEN 1 ELSE 0 END) night "
        f"FROM cdr WHERE case_id=? AND other_valid=1 AND target IN ({','.join('?' * len(sel))}) GROUP BY other, target",
        (case_id, *sel))
    per: dict[str, dict] = defaultdict(dict)
    for r in rows:
        per[r["other"]][r["target"]] = r
    common = []
    for other, by_t in per.items():
        if len(by_t) >= min_targets and other not in sel:
            ev_ids = []
            for t, r in by_t.items():
                ev_ids += [x["id"] for x in db.query(
                    "SELECT id FROM cdr WHERE case_id=? AND target=? AND other=? ORDER BY ts LIMIT 5", (case_id, t, other))]
            evidence = [ctx.ev(r) for r in fetch_cdr(case_id, ids=ev_ids)]
            common.append({
                "number": other, "label": ctx.label(other), "is_suspect": other in ctx.suspects,
                "targets": len(by_t), "total": sum(r["n"] for r in by_t.values()),
                "per_target": [{"target": t, "target_label": ctx.short(t), "count": r["n"], "duration": r["dur"],
                                "night": r["night"], "first": r["first"], "last": r["last"]} for t, r in by_t.items()],
                "evidence": evidence,
            })
    common.sort(key=lambda c: (-c["targets"], -c["total"]))
    return {"selected": sel, "missing": missing, "common": common, "links": direct_links(case_id, sel)}


def direct_links(case_id: int, sel: list[str] | None = None) -> list[dict]:
    """Communications between the selected targets / suspects themselves."""
    ctx = Ctx(case_id)
    nodes = set(sel or [t["number"] for t in targets(case_id)]) | (set(ctx.suspects) if sel is None else set())
    if not nodes:
        return []
    q = ",".join("?" * len(nodes))
    rows = db.query(f"SELECT * FROM cdr WHERE case_id=? AND target IN ({q}) AND other IN ({q}) ORDER BY ts",
                    (case_id, *nodes, *nodes))
    pairs: dict[tuple, dict] = {}
    for r in rows:
        a, b = sorted([r["target"], r["other"]])
        p = pairs.setdefault((a, b), {"a": a, "b": b, "a_label": ctx.short(a), "b_label": ctx.short(b),
                                      "records": [], "night": 0, "duration": 0})
        p["records"].append(r)
    out = []
    for p in pairs.values():
        # the same call may appear in both parties' CDRs - de-duplicate by (minute, duration)
        uniq = {}
        for r in p["records"]:
            k = (r["ts"][:16], r["duration"], r["service"])
            uniq.setdefault(k, r)
        rs = list(uniq.values())
        out.append({"a": p["a"], "b": p["b"], "a_label": p["a_label"], "b_label": p["b_label"],
                    "communications": len(rs), "records_in_cdrs": len(p["records"]),
                    "duration": sum(r["duration"] or 0 for r in rs if r["service"] == "VOICE"),
                    "night": sum(is_night(r["ts"]) for r in rs), "first": rs[0]["ts"], "last": rs[-1]["ts"],
                    "evidence": [ctx.ev(r) for r in p["records"][:30]]})
    out.sort(key=lambda x: -x["communications"])
    return out


def network(case_id: int, selected: list[str] | None = None, min_weight: int = 3, max_contacts_per_target: int = 12) -> dict:
    ctx = Ctx(case_id)
    all_t = [t["number"] for t in targets(case_id)]
    sel = [t for t in (selected or all_t) if t in all_t]
    if not sel:
        return {"nodes": [], "edges": []}
    q = ",".join("?" * len(sel))
    rows = db.query(
        f"SELECT target, other, COUNT(*) n, SUM(COALESCE(duration,0)) dur, MIN(ts) first, MAX(ts) last, "
        f"SUM(CASE WHEN CAST(substr(ts,12,2) AS INT)>=22 OR CAST(substr(ts,12,2) AS INT)<6 THEN 1 ELSE 0 END) night "
        f"FROM cdr WHERE case_id=? AND other_valid=1 AND target IN ({q}) GROUP BY target, other", (case_id, *sel))
    tcount: Counter = Counter(r["other"] for r in rows)
    keep = set(sel)
    by_t: dict[str, list] = defaultdict(list)
    for r in rows:
        by_t[r["target"]].append(r)
    for t, rs in by_t.items():
        rs.sort(key=lambda r: -r["n"])
        for r in rs:
            if tcount[r["other"]] >= 2 or r["other"] in ctx.suspects or r["other"] in sel:
                keep.add(r["other"])
        for r in rs[:max_contacts_per_target]:
            if r["n"] >= min_weight:
                keep.add(r["other"])
    edges, seen_pairs = [], {}
    for r in rows:
        if r["other"] not in keep:
            continue
        a, b = sorted([r["target"], r["other"]])
        if (a, b) in seen_pairs:  # suspect<->suspect seen from both CDRs: keep the larger count
            e = seen_pairs[(a, b)]
            if r["n"] > e["weight"]:
                e.update(weight=r["n"], duration=r["dur"], night=r["night"])
            continue
        e = {"id": f"{a}-{b}", "source": r["target"], "target": r["other"], "weight": r["n"], "duration": r["dur"],
             "night": r["night"], "first": r["first"], "last": r["last"],
             "suspect_link": r["other"] in sel or r["other"] in ctx.suspects}
        seen_pairs[(a, b)] = e
        edges.append(e)
    degree: Counter = Counter()
    for e in edges:
        degree[e["source"]] += 1
        degree[e["target"]] += 1
    nodes = []
    for n in keep:
        s = ctx.suspects.get(n)
        typ = "target" if n in sel else ("suspect" if s else ("common" if tcount[n] >= 2 else "contact"))
        nodes.append({"id": n, "label": (s["label"] + " " + (s["name"] or "")).strip() if s else n, "number": n,
                      "type": typ, "degree": degree[n], "targets_linked": tcount[n] if n not in sel else None})
    return {"nodes": nodes, "edges": edges}


# ---------------------------------------------------------------------------
# Location
# ---------------------------------------------------------------------------
def location_timeline(case_id: int, target: str, start=None, end=None) -> dict:
    ctx = Ctx(case_id)
    recs = fetch_cdr(case_id, target=target, start=start, end=end)
    with_cell = [r for r in recs if r["cell_first"]]
    located = [r for r in with_cell if r["lat"] is not None]
    points = [{"id": r["id"], "ts": r["ts"], "cell": r["cell_first"], "lat": r["lat"], "lon": r["lon"],
               "address": r["address"], "other": r["other"], "direction": r["direction"], "service": r["service"],
               "approx": r.get("loc_approx") or 0, "file": ctx.files.get(r["file_id"]), "row": r["row_no"]} for r in located]
    stays = []
    for r in with_cell:
        if stays and stays[-1]["cell"] == r["cell_first"]:
            s = stays[-1]
            s["end"] = r["ts"]
            s["count"] += 1
            s["ids"].append(r["id"])
        else:
            stays.append({"cell": r["cell_first"], "address": r["address"], "lat": r["lat"], "lon": r["lon"],
                          "approx": r.get("loc_approx") or 0, "area": r.get("loc_note"),
                          "start": r["ts"], "end": r["ts"], "count": 1, "ids": [r["id"]],
                          "file": ctx.files.get(r["file_id"]), "row": r["row_no"]})
    towers: dict[str, dict] = {}
    for r in with_cell:
        t = towers.setdefault(r["cell_first"], {"cell": r["cell_first"], "address": r["address"], "lat": r["lat"],
                                                "lon": r["lon"], "approx": r.get("loc_approx") or 0,
                                                "area": r.get("loc_note"), "count": 0, "night": 0, "days": set(),
                                                "first": r["ts"], "last": r["ts"], "ids": []})
        t["count"] += 1
        t["night"] += is_night(r["ts"])
        t["days"].add(r["ts"][:10])
        t["last"] = r["ts"]
        if len(t["ids"]) < 20:
            t["ids"].append(r["id"])
    top = sorted(towers.values(), key=lambda t: -t["count"])
    for t in top:
        t["days"] = len(t["days"])
    return {"target": target, "points": points, "stays": stays, "towers": top,
            "records": len(recs), "with_cell": len(with_cell), "located": len(located),
            "approx_located": sum(1 for r in located if r.get("loc_approx")),
            "unknown_cells": sorted({r["cell_first"] for r in with_cell if r["lat"] is None})}


def location_all(case_id: int, numbers: list[str] | None = None, start=None, end=None) -> dict:
    """Locations of several target numbers for one combined map."""
    ctx = Ctx(case_id)
    all_t = [t["number"] for t in targets(case_id)]
    sel = [n for n in (numbers or all_t) if n in all_t]
    out = []
    for n in sel:
        loc = location_timeline(case_id, n, start, end)
        for st in loc["stays"]:
            st["ids"] = st["ids"][:20]
        for tw in loc["towers"]:
            tw.pop("ids", None)
        loc.pop("points", None)
        loc["label"] = ctx.short(n)
        out.append(loc)
    # places shared by more than one number (same cell or same position)
    by_place: dict[tuple, dict] = {}
    for loc in out:
        for tw in loc["towers"]:
            if tw["lat"] is None:
                continue
            key = (round(tw["lat"], 4), round(tw["lon"], 4))
            p = by_place.setdefault(key, {"lat": tw["lat"], "lon": tw["lon"], "approx": tw["approx"],
                                          "address": tw["address"], "area": tw.get("area"), "numbers": {}})
            p["approx"] = max(p["approx"], tw["approx"])
            p["numbers"].setdefault(loc["target"], 0)
            p["numbers"][loc["target"]] += tw["count"]
    shared = [{**p, "numbers": [{"number": k, "label": ctx.short(k), "count": v} for k, v in p["numbers"].items()]}
              for p in by_place.values() if len(p["numbers"]) > 1]
    shared.sort(key=lambda p: -sum(x["count"] for x in p["numbers"]))
    return {"targets": out, "shared_places": shared,
            "records": sum(l["records"] for l in out), "with_cell": sum(l["with_cell"] for l in out),
            "located": sum(l["located"] for l in out), "approx_located": sum(l["approx_located"] for l in out),
            "unknown_cells": sorted({c for l in out for c in l["unknown_cells"]})}


def colocation(case_id: int, selected: list[str] | None = None, window_min: int = 30, radius_km: float = 1.0,
               start=None, end=None) -> list[dict]:
    ctx = Ctx(case_id)
    all_t = [t["number"] for t in targets(case_id)]
    sel = [t for t in (selected or all_t) if t in all_t]
    pts = {t: [r for r in fetch_cdr(case_id, target=t, start=start, end=end) if r["lat"] is not None] for t in sel}
    events = []
    for i, a in enumerate(sel):
        for b in sel[i + 1:]:
            A, B = pts[a], pts[b]
            j0 = 0
            for ra in A:
                ta = parse(ra["ts"])
                while j0 < len(B) and parse(B[j0]["ts"]) < ta - timedelta(minutes=window_min):
                    j0 += 1
                j = j0
                while j < len(B) and parse(B[j]["ts"]) <= ta + timedelta(minutes=window_min):
                    rb = B[j]
                    d = haversine_km(ra["lat"], ra["lon"], rb["lat"], rb["lon"])
                    if d <= radius_km:
                        events.append((a, b, ra, rb, d))
                    j += 1
    # group into episodes per pair (gap > 2h starts a new episode)
    episodes: list[dict] = []
    events.sort(key=lambda e: (e[0], e[1], e[2]["ts"]))
    for a, b, ra, rb, d in events:
        last = episodes[-1] if episodes else None
        if last and last["a"] == a and last["b"] == b and parse(ra["ts"]) - parse(last["end"]) <= timedelta(hours=2):
            last["end"] = max(last["end"], ra["ts"], rb["ts"])
            last["start"] = min(last["start"], ra["ts"], rb["ts"])
            last["_ids"].update([ra["id"], rb["id"]])
            last["min_km"] = min(last["min_km"], d)
            last["approx"] = max(last["approx"], ra.get("loc_approx") or 0, rb.get("loc_approx") or 0)
            last["matches"] += 1
        else:
            episodes.append({"a": a, "b": b, "a_label": ctx.short(a), "b_label": ctx.short(b),
                             "start": min(ra["ts"], rb["ts"]), "end": max(ra["ts"], rb["ts"]),
                             "place": ra["address"] or ra["cell_first"], "lat": ra["lat"], "lon": ra["lon"],
                             "approx": max(ra.get("loc_approx") or 0, rb.get("loc_approx") or 0),
                             "min_km": d, "matches": 1, "_ids": {ra["id"], rb["id"]}})
    for e in episodes:
        e["min_km"] = round(e["min_km"], 2)
        e["evidence"] = [ctx.ev(r) for r in fetch_cdr(case_id, ids=sorted(e.pop("_ids"))[:40])]
    episodes.sort(key=lambda e: e["start"])
    return episodes


# ---------------------------------------------------------------------------
# Device (IMEI / IMSI)
# ---------------------------------------------------------------------------
def devices(case_id: int, target: str | None = None) -> dict:
    ctx = Ctx(case_id)
    tlist = [target] if target else [t["number"] for t in targets(case_id)]
    per_target, changes = [], []
    for t in tlist:
        recs = fetch_cdr(case_id, target=t)
        for field, label in (("imei", "IMEI"), ("imsi", "IMSI")):
            seen: dict[str, dict] = {}
            prev = None
            for r in recs:
                v = r[field]
                if not v:
                    continue
                s = seen.setdefault(v, {"value": v, "first": r["ts"], "last": r["ts"], "count": 0,
                                        "first_ev": ctx.ev(r), "last_ev": ctx.ev(r)})
                s["count"] += 1
                s["last"] = r["ts"]
                s["last_ev"] = ctx.ev(r)
                if prev and prev[field] != v:
                    changes.append({"target": t, "target_label": ctx.short(t), "type": label, "from": prev[field],
                                    "to": v, "ts": r["ts"], "last_old_ts": prev["ts"],
                                    "evidence": [ctx.ev(prev), ctx.ev(r)]})
                prev = r
            per_target.append({"target": t, "target_label": ctx.short(t), "type": label,
                               "values": sorted(seen.values(), key=lambda s: s["first"]),
                               "available": any(r[field] for r in recs)})
    # flapping between two values (dual-SIM handsets report 2 IMEIs) - mark
    cnt = Counter((c["target"], c["type"], frozenset([c["from"], c["to"]])) for c in changes)
    for c in changes:
        c["switches_between_pair"] = cnt[(c["target"], c["type"], frozenset([c["from"], c["to"]]))]
    # same IMEI used with multiple numbers (CDR + IPDR)
    usage: dict[str, dict[str, dict]] = defaultdict(dict)
    for r in db.query("SELECT imei, target num, MIN(ts) first, MAX(ts) last, COUNT(*) n, MIN(id) id, 'CDR' src "
                      "FROM cdr WHERE case_id=? AND imei IS NOT NULL GROUP BY imei, target", (case_id,)):
        usage[r["imei"]][r["num"]] = r
    for r in db.query("SELECT imei, msisdn num, MIN(start_ts) first, MAX(start_ts) last, COUNT(*) n, MIN(id) id, 'IPDR' src "
                      "FROM ipdr WHERE case_id=? AND imei IS NOT NULL AND msisdn IS NOT NULL GROUP BY imei, msisdn", (case_id,)):
        usage[r["imei"]].setdefault(r["num"], r)
    shared = []
    for imei, nums in usage.items():
        if len(nums) >= 2:
            ev = fetch_cdr(case_id, ids=[v["id"] for v in nums.values() if v["src"] == "CDR"])
            shared.append({"imei": imei, "numbers": [{"number": n, "label": ctx.short(n), "first": v["first"],
                                                       "last": v["last"], "records": v["n"], "source": v["src"]}
                                                      for n, v in sorted(nums.items(), key=lambda x: x[1]["first"])],
                           "evidence": [ctx.ev(r) for r in ev]})
    changes.sort(key=lambda c: c["ts"])
    return {"per_target": per_target, "changes": changes, "shared_imei": shared}


# ---------------------------------------------------------------------------
# IPDR
# ---------------------------------------------------------------------------
def fetch_ipdr(case_id: int, msisdn=None, start=None, end=None, public_ip=None, ids=None) -> list[dict]:
    sql, p = "SELECT * FROM ipdr WHERE case_id=?", [case_id]
    if msisdn:
        sql += " AND msisdn=?"
        p.append(msisdn)
    if public_ip:
        sql += " AND public_ip=?"
        p.append(public_ip)
    if start:
        sql += " AND COALESCE(end_ts,start_ts)>=?"
        p.append(start)
    if end:
        sql += " AND start_ts<=?"
        p.append(end)
    if ids:
        sql += f" AND id IN ({','.join('?' * len(ids))})"
        p += list(ids)
    return db.query(sql + " ORDER BY start_ts, id", p)


MAX_LOOKUP_ROWS = 400


def ip_lookup(case_id: int, ip: str, ts: str | None = None, port: int | None = None, tolerance_s: int = 60) -> dict:
    """Which subscriber held public IP (IPv4 + port, or IPv6) at time `ts`?
    IPv4: rows active in [start - tol, end + tol]; same public port = STRONG (CGNAT gives each user its own ports).
    IPv6: exact address = STRONG, same /64 prefix = the same subscriber session (operators give one /64 per session).
    Without `ts` every row for that IP is summarised per subscriber."""
    ctx = Ctx(case_id)
    ip = N.norm_ip(ip)
    v6 = N.is_ipv6(ip)
    where, params = ("public_ip=?", [ip]) if not v6 else ("(public_ip6=? OR ip6_prefix=?)", [ip, N.ip6_prefix(ip)])
    base = f"FROM ipdr WHERE case_id=? AND {where}"
    total = db.query_one(f"SELECT COUNT(*) c {base}", [case_id, *params])["c"]
    matched_on = "public"
    if not total:
        where, params = ("(private_ip=? OR dest_ip=?)", [ip, ip])
        base = f"FROM ipdr WHERE case_id=? AND {where}"
        total = db.query_one(f"SELECT COUNT(*) c {base}", [case_id, *params])["c"]
        matched_on = "private_or_destination" if total else None
    sql, p = f"SELECT * {base}", [case_id, *params]
    t = None
    if ts:
        t = parse(ts)
        lo, hi = N.fmt_ts(t - timedelta(seconds=tolerance_s)), N.fmt_ts(t + timedelta(seconds=tolerance_s))
        sql += " AND start_ts<=? AND COALESCE(end_ts,start_ts)>=?"
        p += [hi, lo]
    rows = db.query(sql + " ORDER BY start_ts, id", p)
    matches = []
    STRONG = ("strong", "ipv6_exact", "ipv6_prefix")
    for r in rows:
        if v6 and matched_on == "public":
            # with a time: exact address or same /64 during the session both identify the subscriber session
            strength = "strong" if r["public_ip6"] == ip else "ipv6_prefix"
            if not ts:
                strength = "ipv6_exact" if strength == "strong" else "ip_only"
        elif not ts:
            strength = "ip_only"
        elif port is None or r["public_port"] is None:
            strength = "ip_time"
        elif r["public_port"] == port:
            strength = "strong"
        else:
            strength = "port_mismatch"
        m = {**ctx.ev(r, "ipdr"), "strength": strength, "label": ctx.short(r["msisdn"] or "")}
        if t:
            m["delta_s"] = int((parse(r["start_ts"]) - t).total_seconds())
        matches.append(m)
    # per-subscriber summary (all matching rows, not just the listed ones)
    by: dict = {}
    for m in matches:
        b = by.setdefault(m["msisdn"], {"msisdn": m["msisdn"], "label": m["label"], "rows": 0, "strong": 0, "first": m["ts"],
                                        "last": m["ts"], "ports": set(), "imeis": set(), "cells": set(), "ids": []})
        b["rows"] += 1
        b["strong"] += m["strength"] in STRONG
        b["first"], b["last"] = min(b["first"], m["ts"]), max(b["last"], m["ts"])
        if m["public_port"] is not None:
            b["ports"].add(m["public_port"])
        if m["imei"]:
            b["imeis"].add(m["imei"])
        if m["cell"]:
            b["cells"].add(m["cell"])
        if len(b["ids"]) < 5:
            b["ids"].append(m["id"])
    subs = sorted(by.values(), key=lambda b: (-b["strong"], -b["rows"]))
    for b in subs:
        b["ports_count"], b["ports"] = len(b["ports"]), sorted(b["ports"])[:6]
        b["imeis"], b["cells"] = sorted(b["imeis"]), sorted(b["cells"])[:4]
        b["is_suspect"] = b["msisdn"] in ctx.suspects
    strong = [m for m in matches if m["strength"] in STRONG]
    others = [m for m in matches if m["strength"] not in STRONG]
    if t:
        strong.sort(key=lambda m: abs(m.get("delta_s", 0)))
    return {"ip": ip, "ipv6": v6, "port": port, "ts": ts, "tolerance_s": tolerance_s, "matched_on": matched_on,
            "strong": strong[:MAX_LOOKUP_ROWS], "other": others[:MAX_LOOKUP_ROWS],
            "strong_total": len(strong), "other_total": len(others), "matching_rows": len(matches),
            "subscribers": [b["msisdn"] for b in subs if b["msisdn"]], "by_subscriber": subs, "total_rows_for_ip": total}


def _session_volume_sql(case_id: int, extra: str = "", params=()) -> str:
    """Volumes counted once per session: event-style IPDRs repeat the session volume on every row."""
    return ("SELECT msisdn, SUM(up) up, SUM(down) down, COUNT(*) sessions FROM ("
            " SELECT msisdn, MAX(COALESCE(bytes_up,0)) up, MAX(COALESCE(bytes_down,0)) down FROM ipdr"
            f" WHERE case_id=? AND session_id IS NOT NULL {extra} GROUP BY msisdn, session_id, COALESCE(session_start, '')"
            " UNION ALL"
            " SELECT msisdn, COALESCE(bytes_up,0), COALESCE(bytes_down,0) FROM ipdr"
            f" WHERE case_id=? AND session_id IS NULL {extra}) GROUP BY msisdn")


def ipv6_holders(case_id: int, ip6: str, periods: list | None = None) -> list[dict]:
    """Who held this IPv6 address - exactly, or its /64 network (operators assign one /64 per data session; the address a
    service provider logs is usually the handset's own address inside that /64, so it often differs from the operator's
    record in the last four blocks). Restricted to sessions overlapping the requested period(s) when given."""
    ctx = Ctx(case_id)
    ip6 = N.norm_ip(ip6)
    sql, p = ("SELECT msisdn, COUNT(*) rows, MIN(start_ts) first, MAX(COALESCE(end_ts, start_ts)) last, "
              "SUM(CASE WHEN public_ip6=? THEN 1 ELSE 0 END) exact, GROUP_CONCAT(DISTINCT imei) imeis, MIN(id) first_id "
              "FROM ipdr WHERE case_id=? AND (public_ip6=? OR ip6_prefix=?)", [ip6, case_id, ip6, N.ip6_prefix(ip6)])
    if periods:
        sql += " AND (" + " OR ".join("(start_ts<=? AND COALESCE(end_ts,start_ts)>=?)" for _ in periods) + ")"
        for a, b in periods:
            p += [b, a]
    out = []
    for r in db.query(sql + " GROUP BY msisdn ORDER BY rows DESC", p):
        out.append({**r, "label": ctx.short(r["msisdn"] or ""), "is_suspect": r["msisdn"] in ctx.suspects,
                    "imeis": (r["imeis"] or "").split(",") if r["imeis"] else [], "match": "exact address" if r["exact"] else "same /64 network"})
    return out


def ipdr_summary(case_id: int) -> dict:
    ctx = Ctx(case_id)
    subs = db.query("SELECT msisdn, COUNT(*) events, MIN(start_ts) first, MAX(start_ts) last, "
                    "COUNT(DISTINCT public_ip) ips, COUNT(DISTINCT ip6_prefix) ip6s, COUNT(DISTINCT cell_id) cells, "
                    "SUM(CASE WHEN session_id IS NOT NULL THEN 1 ELSE 0 END) ev_rows, "
                    "GROUP_CONCAT(DISTINCT imei) imeis, GROUP_CONCAT(DISTINCT rat) rats FROM ipdr WHERE case_id=? "
                    "GROUP BY msisdn ORDER BY events DESC", (case_id,))
    vol = {r["msisdn"]: r for r in db.query(_session_volume_sql(case_id), (case_id, case_id))}
    cdr_imeis = defaultdict(set)
    for r in db.query("SELECT DISTINCT target, imei FROM cdr WHERE case_id=? AND imei IS NOT NULL", (case_id,)):
        cdr_imeis[r["imei"]].add(r["target"])
    for s in subs:
        v = vol.get(s["msisdn"]) or {}
        s["up"], s["down"], s["sessions"] = v.get("up") or 0, v.get("down") or 0, v.get("sessions") or s["events"]
        s["label"] = ctx.short(s["msisdn"] or "")
        s["is_suspect"] = s["msisdn"] in ctx.suspects
        s["imeis"] = (s["imeis"] or "").split(",") if s["imeis"] else []
        s["rats"] = (s["rats"] or "").split(",") if s["rats"] else []
        s["imei_in_cdr"] = sorted({ctx.short(t) for i in s["imeis"] for t in cdr_imeis.get(i, ())})
    # files requested for a public IP (LEA "IPDR of PUBLIC IP4 x from .. to ..") -> quick lookups
    requests = []
    for f in db.query("SELECT id, filename, report_json FROM files WHERE case_id=? AND kind='ipdr' ORDER BY id", (case_id,)):
        try:
            import json
            info = (json.loads(f["report_json"] or "{}").get("file_info") or {})
        except ValueError:
            info = {}
        if info.get("input_type") in ("PUBLIC IP", "MSISDN", "IMEI"):
            n = db.query_one("SELECT COUNT(DISTINCT msisdn) n, COUNT(*) c FROM ipdr WHERE file_id=?", (f["id"],))
            req = {"file": f["filename"], "file_id": f["id"], "type": info["input_type"], "value": info.get("input_value"),
                   "period": (info.get("fields") or {}).get("Requested period"), "periods": info.get("periods") or [],
                   "subscribers": n["n"], "rows": n["c"], "ipv6": N.is_ipv6(info.get("input_value") or "")}
            if req["ipv6"]:
                req["resolved"] = ipv6_holders(case_id, req["value"], req["periods"])
            requests.append(req)
    sample = db.query_one("SELECT public_ip, public_port, start_ts FROM ipdr WHERE case_id=? AND public_ip IS NOT NULL "
                          "AND public_port IS NOT NULL ORDER BY id LIMIT 1", (case_id,))
    return {"subscribers": subs, "sessions": sum(s["sessions"] for s in subs), "events": sum(s["events"] for s in subs),
            "has_events": any(s["ev_rows"] for s in subs), "requests": requests, "sample": sample}


def ipdr_cells(case_id: int, msisdn: str, start=None, end=None) -> dict:
    """Where the subscriber used mobile data: cells (with coordinates from the IPDR itself or the cell-site list) and the
    chronological sequence of cell changes."""
    ctx = Ctx(case_id)
    sql, p = ("SELECT i.cell_id, MIN(i.start_ts) first, MAX(i.start_ts) last, COUNT(*) records, "
              "COALESCE(MAX(i.lat), MAX(t.lat)) lat, COALESCE(MAX(i.lon), MAX(t.lon)) lon, MAX(t.address) address "
              "FROM ipdr i LEFT JOIN towers t ON t.case_id=i.case_id AND t.cell_id=i.cell_id "
              "WHERE i.case_id=? AND i.msisdn=? AND i.cell_id IS NOT NULL", [case_id, msisdn])
    if start:
        sql += " AND i.start_ts>=?"
        p.append(start)
    if end:
        sql += " AND i.start_ts<=?"
        p.append(end)
    cells = db.query(sql + " GROUP BY i.cell_id ORDER BY first", p)
    seq, last = [], None
    q, qp = "SELECT start_ts, cell_id, id FROM ipdr WHERE case_id=? AND msisdn=? AND cell_id IS NOT NULL", [case_id, msisdn]
    if start:
        q += " AND start_ts>=?"
        qp.append(start)
    if end:
        q += " AND start_ts<=?"
        qp.append(end)
    for r in db.query(q + " ORDER BY start_ts, id", qp):
        if r["cell_id"] != last:
            seq.append({"ts": r["start_ts"], "cell": r["cell_id"], "id": r["id"]})
            last = r["cell_id"]
    return {"msisdn": msisdn, "label": ctx.short(msisdn), "cells": cells, "sequence": seq[:500], "changes": max(0, len(seq) - 1)}


def app_usage(case_id: int, msisdn: str | None = None, start=None, end=None) -> list[dict]:
    """Service indicators per subscriber. Volume is shown only for one-row-per-session IPDRs; in event-style
    IPDRs the session volume cannot be split between the services used in that session."""
    ctx = Ctx(case_id)
    sql, p = ("SELECT msisdn, COALESCE(service,'Unclassified') service, COUNT(*) sessions, MIN(start_ts) first, "
              "MAX(start_ts) last, SUM(CASE WHEN session_id IS NULL THEN COALESCE(bytes_up,0)+COALESCE(bytes_down,0) END) bytes, "
              f"SUM(CASE WHEN CAST(substr(start_ts,12,2) AS INTEGER)>={NIGHT_START} OR CAST(substr(start_ts,12,2) AS INTEGER)<{NIGHT_END} THEN 1 ELSE 0 END) night, "
              "COUNT(DISTINCT session_id) sess_ids "
              "FROM ipdr WHERE case_id=? AND (dest_ip IS NOT NULL OR dest_port IS NOT NULL)", [case_id])
    if msisdn:
        sql += " AND msisdn=?"
        p.append(msisdn)
    if start:
        sql += " AND COALESCE(end_ts,start_ts)>=?"
        p.append(start)
    if end:
        sql += " AND start_ts<=?"
        p.append(end)
    agg = db.query(sql + " GROUP BY msisdn, COALESCE(service,'Unclassified') ORDER BY msisdn, sessions DESC", p)
    for a in agg:
        a["label"] = ctx.short(a["msisdn"] or "")
        a["events"] = a["sessions"]
        q = ("SELECT id, dest_ip, dest_port FROM ipdr WHERE case_id=? AND msisdn IS ? AND COALESCE(service,'Unclassified')=? "
             "AND (dest_ip IS NOT NULL OR dest_port IS NOT NULL)")
        qp = [case_id, a["msisdn"], a["service"]]
        if start:
            q += " AND COALESCE(end_ts,start_ts)>=?"
            qp.append(start)
        if end:
            q += " AND start_ts<=?"
            qp.append(end)
        ex = db.query(q + " ORDER BY start_ts LIMIT 200", qp)
        a["ids"] = [r["id"] for r in ex[:20]]
        a["dest_ips"] = sorted({(r["dest_ip"] or "?") + (f":{r['dest_port']}" if r["dest_port"] is not None else "") for r in ex})[:8]
    return agg


# ---------------------------------------------------------------------------
# Overview / auto-highlights
# ---------------------------------------------------------------------------
def overview(case_id: int) -> dict:
    ctx = Ctx(case_id)
    tl = targets(case_id)
    summaries = []
    for t in tl:
        s = target_summary(case_id, t["number"])
        s["display"] = t["display"]
        s["label"] = t["label"]
        summaries.append(s)
    highlights = []
    numbers = [t["number"] for t in tl]
    if len(numbers) >= 2:
        cn = common_numbers(case_id, numbers)
        if cn["common"]:
            top = cn["common"][:3]
            highlights.append({"type": "common", "severity": "high",
                               "title": f"{len(cn['common'])} common number(s) across the target CDRs",
                               "detail": "; ".join(f"{c['number']} (linked to {c['targets']} targets, {c['total']} records)" for c in top),
                               "question": "Which numbers are common between the suspects?",
                               "evidence": [e for c in top for e in c["evidence"][:2]]})
        for l in cn["links"][:3]:
            highlights.append({"type": "link", "severity": "medium",
                               "title": f"Direct link {l['a_label']} ↔ {l['b_label']}",
                               "detail": f"{l['communications']} communications ({l['night']} at night), {l['first']} → {l['last']}.",
                               "question": f"Show calls between {l['a']} and {l['b']}",
                               "evidence": l["evidence"][:4]})
    dev = devices(case_id)
    for c in dev["changes"]:
        if c["switches_between_pair"] <= 2:
            highlights.append({"type": "device", "severity": "high",
                               "title": f"{c['type']} change for {c['target_label']}",
                               "detail": f"{c['from']} → {c['to']} between {c['last_old_ts']} and {c['ts']}.",
                               "question": f"Show IMEI and SIM changes for {c['target']}",
                               "evidence": c["evidence"]})
    for s in dev["shared_imei"]:
        highlights.append({"type": "device", "severity": "high",
                           "title": f"Handset IMEI {s['imei']} used with {len(s['numbers'])} numbers",
                           "detail": "; ".join(f"{n['label']} {n['first'][:10]}→{n['last'][:10]} ({n['source']})" for n in s["numbers"]),
                           "question": "Which handsets were shared between numbers?", "evidence": s["evidence"]})
    if len(numbers) >= 2:
        for e in colocation(case_id, numbers)[:5]:
            highlights.append({"type": "colocation", "severity": "medium",
                               "title": f"Co-location {e['a_label']} & {e['b_label']}",
                               "detail": f"Within {e['min_km']} km near {e['place']}, {e['start']} → {e['end']}.",
                               "question": "When were the suspects at the same location?", "evidence": e["evidence"][:4]})
    for s in summaries:
        if s.get("records") and s["night_pct"] >= 10:
            highlights.append({"type": "night", "severity": "low",
                               "title": f"Night activity: {s['display']}",
                               "detail": f"{s['night_pct']}% of communications ({s['night_records']}) between 22:00 and 06:00.",
                               "question": f"Show night activity of {s['target']}", "evidence": []})
    from . import towerdump
    if towerdump.has_dumps(case_id):
        td = towerdump.analyse(case_id, limit=5)
        for l in td["case_links"][:3]:
            highlights.append({"type": "towerdump", "severity": "high",
                               "title": f"Tower dump: {l['label']} linked to the case",
                               "detail": "; ".join(x["text"] for x in l["reasons"]) + f" - seen in {l['dump_count']} dump(s), "
                                         f"{l['first']} → {l['last']}.",
                               "question": f"Was {l['number']} in the tower dumps?", "evidence": l["evidence"]})
        if td["multi_dump"]:
            top = td["multi_dump"][:3]
            highlights.append({"type": "towerdump", "severity": "medium",
                               "title": f"{td['multi_dump_total']} number(s) present in 2 or more tower dumps",
                               "detail": "; ".join(f"{m['label']} ({m['dump_count']} dumps)" for m in top),
                               "question": "Which numbers appear in multiple tower dumps?",
                               "evidence": [e for m in top for e in m["evidence"][:2]]})
    files = db.query("SELECT id, filename, kind, profile, rows_total, rows_imported, rows_rejected, target_number, "
                     "sha256, uploaded_at FROM files WHERE case_id=? ORDER BY id", (case_id,))
    counts = db.query_one("SELECT (SELECT COUNT(*) FROM cdr WHERE case_id=?) cdr, (SELECT COUNT(*) FROM ipdr WHERE case_id=?) ipdr, "
                          "(SELECT COUNT(*) FROM towers WHERE case_id=?) towers, (SELECT COUNT(*) FROM tdump WHERE case_id=?) tdump",
                          (case_id, case_id, case_id, case_id))
    return {"targets": summaries, "highlights": highlights, "files": files, "counts": counts,
            "suspects": list(ctx.suspects.values())}
