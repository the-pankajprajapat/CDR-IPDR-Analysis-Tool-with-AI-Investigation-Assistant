"""Format-agnostic import of CDR / IPDR / cell-tower files.

Pipeline: read raw table -> detect header row -> map columns (operator profile
or synonym auto-mapping, user can override) -> normalise each row -> validate ->
store with original file row numbers -> produce a data-quality report.
"""
from __future__ import annotations

import csv
import re
import hashlib
import io
import json
import os
from collections import Counter
from datetime import datetime

from . import filetype, db, mapping, normalize as N
from .services import classify

MAX_LISTED = 25  # rows listed per warning / rejection reason


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------
def read_table(path: str, max_rows: int | None = None) -> list[list[str]]:
    return read_table_meta(path, max_rows)[0]


def read_table_meta(path: str, max_rows: int | None = None) -> tuple[list[list[str]], dict]:
    """Rows of the data table + {format, format_label, sheet, sheets}. The format is detected from the file content
    (not the extension); in workbooks with several sheets the sheet that looks most like call/IP records is used."""
    return filetype.read_any(path, max_rows, score_fn=mapping.header_score)


def _cell_str(c) -> str:
    if c is None:
        return ""
    if isinstance(c, datetime):
        return N.fmt_ts(c)
    if isinstance(c, float) and c.is_integer():
        return str(int(c))
    return str(c).strip()


def detect_header_row(rows: list[list[str]]) -> int:
    best, best_score = 0, -1
    for i, r in enumerate(rows[:30]):
        sc = mapping.header_score(r)
        if sc > best_score:
            best, best_score = i, sc
    return best


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------
def classify_identifier(v: str) -> str | None:
    """What kind of identifier was a CDR requested for? (LEA portal 'Input Value')."""
    s = N.clean(v).replace(" ", "")
    if not s:
        return None
    if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", s) or N.is_ipv6(s):
        return "PUBLIC IP"
    d = re.sub(r"\D", "", s)
    if re.search(r"[A-Za-z]", s) or "-" in s:
        return "CELL ID"
    if len(d) in (10, 12) and (len(d) == 10 or d.startswith("91")):
        return "MSISDN"
    if len(d) == 15 and d[:3] in ("404", "405"):
        return "IMSI"
    if len(d) in (14, 15, 16):
        return "IMEI"
    return None


def parse_preamble(pre_rows: list[list[str]]) -> dict:
    """Read 'Key :, value' metadata lines above the header (ticket no., input value, subscriber details...)."""
    info: dict = {}
    for r in pre_rows:
        cells = [c for c in r if c is not None and str(c).strip() != ""]
        if len(cells) < 2:
            continue
        key = str(cells[0]).strip().rstrip(":").strip()
        if not key or len(key) > 60:
            continue
        info[key] = N.clean(cells[1])
    # free-text title lines, e.g. Airtel:  BHARTI AIRTEL LIMITED / RAJASTHAN /
    #   Call Details of CELL ID '404-70-1402-164110430' from '24-Sep-2026 11:00:00' to '24-Sep-2026 14:00:00'
    singles = [N.clean(c) for r in pre_rows for c in r[:1] if c and len([x for x in r if x and str(x).strip()]) == 1]
    for t in singles:
        m = re.search(r"details of\s+(cell ?id|msisdn|mobile(?: no)?|imei|imsi)\s*'?([^'\s]+)'?\s+from\s+'?([^']+?)'?\s+to\s+'?([^']+?)'?\s*$", t, re.I)
        # Airtel IPDR headings: "Dynamic IPDR OF Mobile No : 98.. from A to B", "Dynamic IPDR OF PUBLIC IP4 : 106.. from A to B",
        #   "GPRS OF PRIVATE IP6 : 2401:4900:.. from A to B and  from C to D"
        m2 = re.search(r"\b(?:ipdr|gprs|data(?: session)?s?)\s+(?:details\s+)?of\s+(mobile ?(?:no\.?|number)?|msisdn|(?:public|private)? ?ip ?v?[46]?|imei|imsi)"
                       r"\s*:?\s*([0-9A-Fa-f.:]+)\s+from\s+(.+?)\s*$", t, re.I)
        if m2 and not m:
            what = re.sub(r"\s+", " ", m2.group(1)).upper()
            info.setdefault("Requested for", f"{what} {m2.group(2)}")
            parts = [re.split(r"\s+to\s+", x.strip(), maxsplit=1) for x in re.split(r"\s+and\s+(?:from\s+)?", m2.group(3), flags=re.I)]
            info.setdefault("Requested period", "; ".join(" to ".join(x) for x in parts))
            per = []
            for x in parts:
                a, b = (N.parse_datetime(x[0]), N.parse_datetime(x[1]) if len(x) > 1 else None)
                if a:
                    per.append([N.fmt_ts(a), N.fmt_ts(b or a)])
            info["_periods"] = per
            info["_input"] = m2.group(2)
            info.setdefault("Report", "IPDR")
        elif m:
            info.setdefault("Requested for", f"{m.group(1).upper()} {m.group(2)}")
            info.setdefault("Requested period", f"{m.group(3)} to {m.group(4)}")
            info["_input"] = m.group(2)
        elif re.search(r"\b(limited|ltd|telecom|infocomm|airtel|jio|vodafone|bsnl|idea)\b", t, re.I):
            info.setdefault("Operator", t.strip())
        elif re.fullmatch(r"[A-Za-z &().-]{3,40}", t.strip()) and "Circle" not in info:
            info["Circle"] = t.strip().title()
    out: dict = {"fields": {k: v for k, v in info.items() if not k.startswith("_")}}
    if info.get("_input"):
        out["input_value"] = N.norm_ip(info["_input"]) if N.is_ipv6(info["_input"]) else info["_input"]
        out["input_type"] = classify_identifier(info["_input"])
    if info.get("_periods"):
        out["periods"] = info["_periods"]
    for k, v in info.items():
        kl = k.lower()
        if kl.startswith("input value") or kl in ("msisdn", "target", "target number", "imei", "cell id"):
            out["input_value"] = v
            out["input_type"] = classify_identifier(v)
        elif kl.startswith("total records") or kl == "record count":
            n = N.to_int(v)
            if n is not None:
                out["total_records"] = n
    return out


FOOTER_RE = re.compile(r"^\s*(this is (a )?system generated|system generated|disclaimer|note\s*:|end of (the )?report|"
                       r"\*{3,}|-{5,}|page \d+ of)", re.I)


def _is_data_row(r) -> bool:
    """Footer/comment lines (e.g. 'Disclaimer : system generated data', 'This is System generated report, and needs no
    signature.') are not data: at most one non-empty cell, or a typical footer sentence."""
    cells = [str(c).strip() for c in r if c and str(c).strip()]
    return len(cells) >= 2 and not FOOTER_RE.match(cells[0])


_PRIVATE4 = re.compile(r"^(10\.|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.|172\.(1[6-9]|2\d|3[01])\.|192\.168\.)")


def sniff_ip_columns(headers, rows, hr, mp: dict) -> dict:
    """Columns not mapped by name whose *values* are IP addresses (e.g. a column just called "IP"):
    IPv6 -> public IPv6, private/CGNAT IPv4 (10/8, 100.64/10, 172.16/12, 192.168/16) -> private IP, other IPv4 -> public IP.
    Only fills fields that are still free."""
    used = set(mp.values())
    out: dict = {}
    for i, h in enumerate(headers):
        if not h or h in mp:
            continue
        vals = [N.clean(r[i]) for r in rows[hr + 1:hr + 201] if i < len(r) and _is_data_row(r) and N.clean(r[i])]
        if len(vals) < 1:
            continue
        v6 = sum(1 for v in vals if N.is_ipv6(v))
        v4 = [v for v in vals if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", v)]
        if v6 >= 0.8 * len(vals):
            f = "public_ip6"
        elif len(v4) >= 0.8 * len(vals):
            f = "private_ip" if sum(1 for v in v4 if _PRIVATE4.match(v)) >= 0.8 * len(v4) else "public_ip"
        else:
            continue
        if f not in used:
            out[h] = f
            used.add(f)
    return out


OPERATORS = [(r"airtel|bharti", "Airtel"), (r"\bjio\b|reliance", "Jio"), (r"vodafone|\bidea\b|\bvil\b|\bvi\b", "Vi (Vodafone Idea)"),
             (r"\bbsnl\b|bharat sanchar", "BSNL"), (r"\bmtnl\b", "MTNL")]
KIND_FILENAME_HINTS = [("ipdr", r"\bipdr\b|\bgprs\b|\bdata ?session"), ("towerdump", r"tower.?dump|\bdump\b|\btd\b"),
                       ("tower", r"cell.?site|\bbts\b|tower.?list|cell.?list|site.?list"), ("cdr", r"\bcdr\b")]


def _operator(info: dict, profile: dict | None, filename: str, preamble: list) -> str | None:
    text = " ".join([filename.replace("_", " "), str((info.get("fields") or {}).get("Operator", "")),
                     " ".join(" ".join(str(c) for c in r if c) for r in preamble[:12]),
                     profile["name"].split("(")[-1] if profile else ""]).lower()
    return next((name for rx, name in OPERATORS if re.search(rx, text)), None)


def _detect_kind(headers, rows, hr, info, profile, filename):
    """Decide CDR / IPDR / cell-site list / tower dump. Returns (kind, confidence, reasons)."""
    reasons: list[str] = []
    fname = filename.lower().replace("_", " ").replace("-", " ")
    hint = next((k for k, rx in KIND_FILENAME_HINTS if re.search(rx, fname)), None)
    if (info.get("fields") or {}).get("Report") == "IPDR":
        hint = "ipdr"
        what = "IPv6" if N.is_ipv6(info.get("input_value") or "") else info.get("input_type")
        reasons.append("File heading says IPDR" + (f" of {what} {info.get('input_value')}" if info.get("input_type") else ""))
    if profile:
        kind = profile["kind"]
        reasons.append(f"Columns match the known layout “{profile['name']}”")
    else:
        kind = mapping.guess_kind(headers)
        hs = " | ".join(mapping.norm_header(h) for h in headers)
        if kind == "ipdr":
            reasons.append("Has IP-address columns (public / private / destination IP)")
        elif kind == "tower":
            reasons.append("Has latitude / longitude columns but no call columns")
        else:
            got = [w for w, rx in (("phone numbers", r"party|calling|called|msisdn|number|mobile"), ("date/time", r"date|time"),
                                   ("duration", r"dur"), ("call type", r"type|direction")) if re.search(rx, hs)]
            if got:
                reasons.append("Has call-record columns: " + ", ".join(got))
    # the heading says IPDR/GPRS: trust it when the IPDR columns are there (by name or by IP-looking values)
    if hint == "ipdr" and kind != "ipdr" and not profile:
        mp6 = mapping.auto_map(headers, "ipdr")
        mp6.update(sniff_ip_columns(headers, rows, hr, mp6))
        if not mapping.missing_required(mp6, "ipdr"):
            kind = "ipdr"
            reasons.append("Columns contain subscriber, session time and IP-address values")
    # if the guessed kind lacks required columns but another kind is complete, use that one
    if mapping.missing_required(mapping.auto_map(headers, kind) if not profile else profile["mapping"], kind):
        order = ([hint] if hint in ("cdr", "ipdr", "tower") else []) + ["cdr", "ipdr", "tower"]
        for alt in dict.fromkeys(order):
            if alt != kind and not mapping.missing_required(mapping.auto_map(headers, alt), alt):
                reasons.append(f"Switched to {mapping.KIND_LABELS[alt]} – its required columns are all present")
                kind = alt
                break
    if kind == "cdr":
        tmp = profile["mapping"] if profile else mapping.auto_map(headers, "cdr")
        tcol = next((h for h, f in tmp.items() if f == "target_number"), None)
        distinct_a = len({N.norm_number(dict(zip(headers, r)).get(tcol))[0] for r in rows[hr + 1:] if _is_data_row(r)}) if tcol else 0
        if info.get("input_type") == "CELL ID":
            kind = "towerdump"
            reasons.append(f"File header says it was requested for CELL ID {info.get('input_value')}")
        elif distinct_a >= 15:
            kind = "towerdump"
            reasons.append(f"{distinct_a} different A-party numbers in the first rows (a CDR has one target)")
        elif hint == "towerdump":
            kind = "towerdump"
            reasons.append("File name says tower dump")
        elif info.get("input_type"):
            reasons.append(f"Requested for {info['input_type']} {info.get('input_value')}")
    if hint and hint == kind and not any("File name" in r for r in reasons):
        reasons.append("File name agrees")
    missing = mapping.missing_required(mapping.auto_map(headers, kind), kind) if not (profile and profile["kind"] in (kind, "cdr")) else []
    if missing:
        conf = "low"
    elif profile or len(reasons) >= 2:
        conf = "high"
    else:
        conf = "medium"
    return kind, conf, reasons


def preview(path: str, kind: str | None = None, header_row: int | None = None, filename: str | None = None) -> dict:
    rows, meta = read_table_meta(path, max_rows=400)
    if not rows or not any(any(c for c in r) for r in rows):
        raise ValueError("File is empty or contains no table")
    filename = filename or os.path.basename(path)
    hr = detect_header_row(rows) if header_row is None else header_row
    headers = _dedupe_headers(rows[hr])
    info = parse_preamble(rows[:hr])
    profile = mapping.match_profile(headers)
    kind_guess, conf, reasons = _detect_kind(headers, rows, hr, info, profile, filename)
    kind = kind or kind_guess
    if profile and (profile["kind"] == kind or (profile["kind"] == "cdr" and kind == "towerdump")):
        mp = {h: f for h, f in profile["mapping"].items() if h in headers}
    else:
        profile = None
        mp = mapping.auto_map(headers, kind)
    if kind == "ipdr":
        mp.update(sniff_ip_columns(headers, rows, hr, mp))
    missing = mapping.missing_required(mp, kind)
    if missing:
        conf = "low"
    if meta["sheet"] and len(meta["sheets"]) > 1:
        reasons.insert(0, f"Workbook has {len(meta['sheets'])} sheets – using “{meta['sheet']}”")
    if hr:
        reasons.append(f"Column headings found on row {hr + 1} (rows above are file details)")
    detected = {**meta, "kind": kind_guess, "kind_label": mapping.KIND_LABELS[kind_guess], "confidence": conf,
                "reasons": reasons, "operator": _operator(info, profile, filename, rows[:hr]), "header_row": hr + 1}
    sample = [dict(zip(headers, r)) for r in rows[hr + 1: hr + 11]]
    return {
        "kind": kind, "kind_guess": kind_guess, "header_row": hr, "headers": headers,
        "profile": profile["name"] if profile else None, "mapping": mp,
        "missing_required": missing, "detected": detected,
        "field_options": {k: mapping.field_options(k) for k in mapping.FIELDS_BY_KIND},
        "sample": sample, "preamble": [r for r in rows[:hr] if any(r)], "file_info": info,
    }


def _dedupe_headers(hs: list[str]) -> list[str]:
    seen: Counter = Counter()
    out = []
    for i, h in enumerate(hs):
        h = (h or "").strip() or f"Column {i + 1}"
        seen[h] += 1
        out.append(h if seen[h] == 1 else f"{h} ({seen[h]})")
    return out


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------
class Report:
    def __init__(self):
        self.rejected: dict[str, list[int]] = {}
        self.warnings: dict[str, list[int]] = {}
        self.warning_msgs: dict[str, str] = {}

    def reject(self, reason: str, row: int):
        self.rejected.setdefault(reason, []).append(row)

    def warn(self, key: str, row: int, msg: str):
        self.warnings.setdefault(key, []).append(row)
        self.warning_msgs[key] = msg

    def to_dict(self):
        return {
            "rejected": [{"reason": k, "count": len(v), "rows": v[:MAX_LISTED]} for k, v in self.rejected.items()],
            "warnings": [{"type": k, "message": self.warning_msgs[k], "count": len(v), "rows": v[:MAX_LISTED]}
                         for k, v in self.warnings.items()],
        }


def import_file(case_id: int, path: str, filename: str, kind: str, col_map: dict[str, str], header_row: int,
                user_id: int | None, profile: str | None = None, target_override: str | None = None) -> dict:
    missing = mapping.missing_required(col_map, kind)
    if missing:
        raise ValueError("Required field(s) not mapped: " + "; ".join(missing))
    rows, meta = read_table_meta(path)
    headers = _dedupe_headers(rows[header_row])
    idx = {f: headers.index(h) for h, f in col_map.items() if f and h in headers}
    data = rows[header_row + 1:]
    sha = sha256_file(path)

    dup = db.query_one("SELECT id, filename FROM files WHERE case_id=? AND sha256=?", (case_id, sha))
    if dup:
        raise ValueError(f"This exact file was already imported in this case as '{dup['filename']}' (SHA-256 match).")

    file_id = db.execute(
        "INSERT INTO files (case_id, filename, stored_path, kind, profile, mapping_json, header_row, sha256, uploaded_by) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (case_id, filename, path, kind, profile, json.dumps(col_map), header_row, sha, user_id),
    )
    rep = Report()
    info = parse_preamble(rows[:header_row])
    fn = {"cdr": _import_cdr, "ipdr": _import_ipdr, "tower": _import_towers, "towerdump": _import_tdump}[kind]
    try:
        stats = fn(case_id, file_id, data, idx, header_row, rep, target_override)
    except Exception:
        db.execute("DELETE FROM files WHERE id=?", (file_id,))
        raise

    present = set(idx.keys())
    if "latlon" in present:
        present |= {"lat", "lon"}
    missing_fields = [{"field": f, "label": mapping.FIELDS_BY_KIND[kind][f][0], "impact": msg}
                      for f, msg in mapping.FIELD_IMPACT[kind].items() if f not in present]
    if kind == "cdr" and "lat" in missing_fields and "cell_first" not in present:
        pass
    rows_total = len([r for r in data if _is_data_row(r)])
    notes = len([r for r in data if any(str(c).strip() for c in r) and not _is_data_row(r)])
    if notes:
        rep.warn("footer_lines", 0, f"{notes} footer/comment line(s) (e.g. disclaimer) skipped - not data.")
    if info.get("total_records") is not None and info["total_records"] != rows_total:
        rep.warn("record_count_mismatch", 0, f"File header states {info['total_records']} records but {rows_total} data rows "
                                             "were found - the file may be incomplete or truncated.")
    if kind == "cdr" and info.get("input_type") in ("IMEI", "IMSI"):
        rep.warn("requested_by_device", 0, f"This CDR was requested by {info['input_type']} {info.get('input_value')} - it "
                                           "can contain several phone numbers used in that device/SIM.")
    report = {
        "file": filename, "kind": kind, "profile": profile or "Auto-detected mapping", "sha256": sha,
        "header_row": header_row + 1, "mapping": col_map, "file_info": info,
        "format": meta["format"], "format_label": meta["format_label"], "sheet": meta["sheet"],
        "rows_total": rows_total,
        "rows_imported": stats["imported"], "rows_rejected": sum(len(v) for v in rep.rejected.values()),
        "missing_fields": missing_fields, **rep.to_dict(), **stats.get("extra", {}),
    }
    db.execute(
        "UPDATE files SET rows_total=?, rows_imported=?, rows_rejected=?, report_json=?, target_number=? WHERE id=?",
        (report["rows_total"], report["rows_imported"], report["rows_rejected"], json.dumps(report),
         ",".join(stats.get("targets", [])) or None, file_id),
    )
    resolve_locations(case_id)
    report["file_id"] = file_id
    return report


def _latlon(row, idx):
    """(lat, lon) from separate latitude/longitude columns or one combined 'lat/long' column."""
    lat, lon = N.to_float(_get(row, idx, "lat")), N.to_float(_get(row, idx, "lon"))
    if (lat is None or lon is None) and "latlon" in idx:
        ll = N.split_latlon(_get(row, idx, "latlon"))
        if ll:
            return ll
    if lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180 and not (lat == 0 and lon == 0):
        return lat, lon
    return None, None


def _get(row, idx, field):
    i = idx.get(field)
    if i is None or i >= len(row):
        return ""
    return row[i]


def _file_row(header_row: int, i: int) -> int:
    """1-based row number as seen in a spreadsheet viewer."""
    return header_row + 2 + i


def _import_cdr(case_id, file_id, data, idx, header_row, rep: Report, target_override):
    has_target = "target_number" in idx
    has_cc = "calling_number" in idx and "called_number" in idx
    override = N.norm_number(target_override)[0] if target_override else None

    file_target = override
    if not file_target and not has_target:
        # infer the subscriber of this CDR: the number present in (almost) every row
        cnt: Counter = Counter()
        for r in data:
            for f in ("calling_number", "called_number", "other_number"):
                n, k = N.norm_number(_get(r, idx, f))
                if k in ("mobile", "landline"):
                    cnt[n] += 1
        if cnt:
            file_target = cnt.most_common(1)[0][0]
        if not file_target:
            raise ValueError("Could not determine the target (subscriber) number of this CDR. Map a target column "
                             "or enter the target number manually.")

    out, seen = [], {}
    min_ts = max_ts = None
    targets: Counter = Counter()
    nonstd: Counter = Counter()
    # records already in the case from other files (e.g. IMEI-based CDR overlapping the MSISDN-based CDR)
    existing: dict = {}
    fnames = {f["id"]: f["filename"] for f in db.query("SELECT id, filename FROM files WHERE case_id=?", (case_id,))}
    for e in db.query("SELECT file_id, target, other, ts, direction, duration, service FROM cdr WHERE case_id=?", (case_id,)):
        existing.setdefault((e["target"], e["other"], e["ts"], e["direction"], e["duration"], e["service"]), e["file_id"])
    overlap: Counter = Counter()
    for i, r in enumerate(data):
        if not _is_data_row(r):
            continue
        rn = _file_row(header_row, i)
        ts = N.parse_datetime(_get(r, idx, "datetime"), _get(r, idx, "date"), _get(r, idx, "time"))
        if ts is None:
            rep.reject("Missing or invalid date/time", rn)
            continue
        if "time" not in idx and "datetime" not in idx:
            rep.warn("date_only", rn, "Only a date is available (no time) - time set to 00:00:00.")

        raw_dir = _get(r, idx, "call_type")
        direction = N.norm_direction(raw_dir)
        service = N.norm_service(raw_dir, _get(r, idx, "service"))

        if has_target and not override:
            target, tk = N.norm_number(_get(r, idx, "target_number"))
            other_raw = _get(r, idx, "other_number")
            if not other_raw and has_cc:
                c1, c2 = N.norm_number(_get(r, idx, "calling_number"))[0], N.norm_number(_get(r, idx, "called_number"))[0]
                other_raw = c2 if c1 == target else c1
            other, ok = N.norm_number(other_raw)
        elif has_cc:
            calling, ck = N.norm_number(_get(r, idx, "calling_number"))
            called, dk = N.norm_number(_get(r, idx, "called_number"))
            target = file_target
            if direction == "OUT" or (direction is None and calling == target):
                other, ok = called, dk
                direction = direction or "OUT"
            elif direction == "IN" or (direction is None and called == target):
                other, ok = calling, ck
                direction = direction or "IN"
            else:
                # neither column contains the target - take the non-target party
                other, ok = (called, dk) if calling == target else (calling, ck)
            if target not in (calling, called) and ck != "invalid" and dk != "invalid":
                rep.warn("target_not_in_row", rn, "Row does not contain the target number in calling/called columns.")
            if ck == "invalid" or dk == "invalid":
                ok = "invalid"
            tk = "mobile"
        else:
            target, tk = file_target, "mobile"
            other, ok = N.norm_number(_get(r, idx, "other_number"))

        if not target or tk in ("empty", "invalid"):
            rep.reject("Missing or invalid target number", rn)
            continue
        if ok == "empty":
            rep.reject("Missing other-party (B party) number", rn)
            continue
        if ok == "invalid":
            rep.reject("Malformed other-party number", rn)
            continue
        if ok in ("sender_id", "short_code", "international"):
            nonstd[ok] += 1
            rep.warn("non_standard_number", rn, "Non-standard party (SMS sender ID / short code / international) - "
                                                 "kept, but excluded from common-number analysis.")
        if direction is None:
            rep.warn("unknown_direction", rn, "Call direction could not be determined.")

        dur = N.parse_duration(_get(r, idx, "duration")) if "duration" in idx else None
        if "duration" in idx and service == "VOICE":
            if dur is None:
                rep.warn("missing_duration", rn, "Duration missing or unparseable - stored as empty.")
            elif dur < 0:
                rep.warn("negative_duration", rn, "Negative duration - stored as empty.")
                dur = None
        cell_f = N.norm_cell(_get(r, idx, "cell_first"))
        cell_l = N.norm_cell(_get(r, idx, "cell_last")) or cell_f
        if "cell_first" in idx and not cell_f and service == "VOICE":
            rep.warn("missing_cell", rn, "Cell ID missing on a voice call - record has no location.")
        imei = N.clean(_get(r, idx, "imei"))
        imei = "".join(ch for ch in imei if ch.isdigit()) or ("" if not imei else imei)
        if "imei" in idx and not imei:
            rep.warn("missing_imei", rn, "IMEI missing for this record.")
        imsi = N.clean(_get(r, idx, "imsi"))

        key = (target, other, N.fmt_ts(ts), direction, dur, service)
        if key in seen:
            rep.warn("duplicate", rn, f"Exact duplicate record - not imported again.")
            continue
        if key in existing:
            overlap[fnames.get(existing[key], "another file")] += 1
            rep.warn("cross_file_duplicate", rn, "Record already imported from another file of this case (e.g. an IMEI-based "
                                                 "and a number-based CDR of the same subscriber) - not imported again.")
            continue
        seen[key] = rn
        targets[target] += 1
        min_ts = ts if min_ts is None or ts < min_ts else min_ts
        max_ts = ts if max_ts is None or ts > max_ts else max_ts
        out.append((case_id, file_id, rn, target, other, 1 if ok in ("mobile", "landline") else 0, direction, service,
                    N.fmt_ts(ts), dur, cell_f or None, cell_l or None, imei or None, imsi or None,
                    N.clean(_get(r, idx, "roaming")) or None, *_latlon(r, idx), N.clean(_get(r, idx, "address")) or None))

    with db.tx() as conn:
        conn.executemany(
            "INSERT INTO cdr (case_id, file_id, row_no, target, other, other_valid, direction, service, ts, duration, "
            "cell_first, cell_last, imei, imsi, roaming, lat, lon, address) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            out,
        )
        # cells with inline coordinates also become tower references for the case
        inline = {}
        for row in out:
            if row[10] and row[15] is not None and row[16] is not None:
                inline.setdefault(row[10], (row[2], row[15], row[16], row[17]))
        for cell, (rn, lat, lon, addr) in inline.items():
            exists = conn.execute("SELECT 1 FROM towers WHERE case_id=? AND cell_id=?", (case_id, cell)).fetchone()
            if not exists:
                conn.execute("INSERT INTO towers (case_id, file_id, row_no, cell_id, lat, lon, address, operator) "
                             "VALUES (?,?,?,?,?,?,?,?)", (case_id, file_id, rn, cell, lat, lon, addr, "from CDR"))
    extra = {"targets": [t for t, _ in targets.most_common()],
             "date_range": [N.fmt_ts(min_ts) if min_ts else None, N.fmt_ts(max_ts) if max_ts else None]}
    if overlap:
        extra["overlap_with"] = [{"file": f, "records": n} for f, n in overlap.most_common()]
    if len(targets) > 1:
        rep.warn("multiple_targets", 0, f"File contains {len(targets)} target numbers: " + ", ".join(list(targets)[:5]))
    return {"imported": len(out), "targets": extra["targets"], "extra": extra}


def _import_tdump(case_id, file_id, data, idx, header_row, rep: Report, _target):
    has_target = "target_number" in idx
    existing: dict = {}
    for e in db.query("SELECT a_party, b_party, ts, direction, duration FROM tdump WHERE case_id=?", (case_id,)):
        existing[(e["a_party"], e["b_party"], e["ts"], e["direction"], e["duration"])] = 1
    out, seen = [], set()
    a_parties: Counter = Counter()
    cells: Counter = Counter()
    coords: dict = {}
    imeis = set()
    min_ts = max_ts = None
    for i, r in enumerate(data):
        if not _is_data_row(r):
            continue
        rn = _file_row(header_row, i)
        ts = N.parse_datetime(_get(r, idx, "datetime"), _get(r, idx, "date"), _get(r, idx, "time"))
        if ts is None:
            rep.reject("Missing or invalid date/time", rn)
            continue
        raw_dir = _get(r, idx, "call_type")
        direction = N.norm_direction(raw_dir)
        service = N.norm_service(raw_dir, _get(r, idx, "service"))
        if has_target:
            a, ak = N.norm_number(_get(r, idx, "target_number"))
            b, bk = N.norm_number(_get(r, idx, "other_number") or (_get(r, idx, "called_number") if direction != "IN" else _get(r, idx, "calling_number")))
        else:  # calling/called columns: the A party is the one on this site
            c1, k1 = N.norm_number(_get(r, idx, "calling_number"))
            c2, k2 = N.norm_number(_get(r, idx, "called_number"))
            (a, ak), (b, bk) = ((c2, k2), (c1, k1)) if direction == "IN" else ((c1, k1), (c2, k2))
        if ak not in ("mobile", "landline"):
            rep.reject("Missing or invalid A-party (subscriber on site) number", rn)
            continue
        if bk == "invalid":
            rep.warn("malformed_b_party", rn, "Malformed B-party number - kept, excluded from link analysis.")
        dur = N.parse_duration(_get(r, idx, "duration")) if "duration" in idx else None
        if dur is not None and dur < 0:
            rep.warn("negative_duration", rn, "Negative duration - stored as empty.")
            dur = None
        raw_cell = N.clean(_get(r, idx, "cell_first"))
        cell = N.norm_cell(raw_cell)
        if raw_cell and not cell and raw_cell.strip("-"):
            rep.warn("incomplete_cell", rn, "Cell ID incomplete (e.g. '404-70--') - record kept, cell treated as unknown.")
        imei = "".join(ch for ch in N.clean(_get(r, idx, "imei")) if ch.isdigit())
        if cell and cell not in coords:
            lat, lon = _latlon(r, idx)
            if lat is not None:
                coords[cell] = (rn, lat, lon, N.clean(_get(r, idx, "address")) or None)
        key = (a, b or None, N.fmt_ts(ts), direction, dur)
        if key in seen:
            rep.warn("duplicate", rn, "Exact duplicate record - not imported again.")
            continue
        if key in existing:
            rep.warn("cross_file_duplicate", rn, "Record already present in another tower dump of this case (overlapping "
                                                 "dumps) - not imported again.")
            continue
        seen.add(key)
        a_parties[a] += 1
        if cell:
            cells[cell] += 1
        if imei:
            imeis.add(imei)
        min_ts = ts if min_ts is None or ts < min_ts else min_ts
        max_ts = ts if max_ts is None or ts > max_ts else max_ts
        out.append((case_id, file_id, rn, a, b or None, 1 if bk in ("mobile", "landline") else 0, direction, service,
                    N.fmt_ts(ts), dur, cell or None, imei or None, N.clean(_get(r, idx, "imsi")) or None,
                    N.clean(_get(r, idx, "roaming")) or None, N.clean(_get(r, idx, "address")) or None))
    with db.tx() as conn:
        conn.executemany(
            "INSERT INTO tdump (case_id, file_id, row_no, a_party, b_party, b_valid, direction, service, ts, duration, cell_id, "
            "imei, imsi, roaming, address) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", out)
        # cells whose coordinates are given in the dump become (exact) tower references for the case
        for cell, (rn, lat, lon, addr) in coords.items():
            if not conn.execute("SELECT 1 FROM towers WHERE case_id=? AND cell_id=?", (case_id, cell)).fetchone():
                conn.execute("INSERT INTO towers (case_id, file_id, row_no, cell_id, lat, lon, address, operator) "
                             "VALUES (?,?,?,?,?,?,?,?)", (case_id, file_id, rn, cell, lat, lon, addr, "from tower dump"))
    extra = {"date_range": [N.fmt_ts(min_ts) if min_ts else None, N.fmt_ts(max_ts) if max_ts else None],
             "dump": {"unique_numbers": len(a_parties), "unique_imeis": len(imeis),
                      "cells": [{"cell_id": c, "records": n, "lat": coords.get(c, (0, None))[1],
                                 "lon": coords.get(c, (0, None, None))[2]} for c, n in cells.most_common(10)]}}
    return {"imported": len(out), "targets": [], "extra": extra}


def _import_ipdr(case_id, file_id, data, idx, header_row, rep: Report, _target):
    """IPDR rows. Two layouts are common:
    - one row per session (start, end, volume of that session)
    - one row per connection *event* inside a session (Airtel/LEA format: Event_Start_Time + Session_Start/End_Time +
      Charging_ID; the session volume is repeated on every event row).
    For event rows start_ts = event time and end_ts = session end, so 'which subscriber held IP:port at time T'
    checks the connection itself; volumes are later counted once per session (session_id)."""
    out = []
    subs: Counter = Counter()
    sessions: dict = {}
    min_ts = max_ts = None
    has_event = "event_ts" in idx
    v6_only = 0
    for i, r in enumerate(data):
        if not _is_data_row(r):
            continue
        rn = _file_row(header_row, i)
        sess_st = N.parse_datetime(_get(r, idx, "start_ts")) if "start_ts" in idx else None
        ev = N.parse_datetime(_get(r, idx, "event_ts")) if has_event else None
        st = ev or sess_st
        if st is None:
            rep.reject("Missing or invalid session/event time", rn)
            continue
        en = N.parse_datetime(_get(r, idx, "end_ts")) if "end_ts" in idx else None
        if "end_ts" in idx and en is None:
            rep.warn("missing_end", rn, "Session end missing/invalid - treated as instantaneous.")
        if en and en < st:
            if has_event and sess_st and en >= sess_st:
                rep.warn("event_after_end", rn, "Event time is after the session end - session end ignored for this row.")
            else:
                rep.warn("end_before_start", rn, "Session end is before start - end ignored.")
            en = None
        pub = N.norm_ip(_get(r, idx, "public_ip"))
        pub6 = N.norm_ip(_get(r, idx, "public_ip6"))
        priv = N.norm_ip(_get(r, idx, "private_ip"))
        if pub6 and not N.is_ipv6(pub6):
            pub6 = ""
        if pub and N.is_ipv6(pub) and not pub6:   # an IPv6 address in the 'public IP' column
            pub, pub6 = "", pub
        if not pub and not priv and not pub6:
            rep.reject("Missing IP address", rn)
            continue
        if not pub and pub6:
            v6_only += 1
        port = N.to_int(_get(r, idx, "public_port"))
        if "public_port" in idx and port is None:
            raw = N.clean(_get(r, idx, "public_ip"))
            if raw.count(":") == 1:   # IPv4:port in one column
                port = N.to_int(raw.rsplit(":", 1)[1])
        if "public_port" in idx and port is None and pub:
            rep.warn("missing_port", rn, "Public port missing - CGNAT correlation for this row relies on IP + time only.")
        msisdn, mk = N.norm_number(_get(r, idx, "msisdn"))
        if mk in ("empty", "invalid"):
            rep.warn("missing_msisdn", rn, "Subscriber MSISDN missing/invalid.")
        dip = N.norm_ip(_get(r, idx, "dest_ip")) or N.norm_ip(_get(r, idx, "dest_ip6"))
        dport = N.to_int(_get(r, idx, "dest_port"))
        sid = N.clean(_get(r, idx, "session_id")) or None
        lat, lon = _latlon(r, idx)
        subs[msisdn] += 1
        if sid:
            sessions.setdefault((msisdn, sid, sess_st), 0)
        min_ts = st if min_ts is None or st < min_ts else min_ts
        max_ts = st if max_ts is None or st > max_ts else max_ts
        out.append((case_id, file_id, rn, msisdn or None, N.clean(_get(r, idx, "imsi")) or None,
                    N.clean(_get(r, idx, "imei")) or None, priv or None, pub or None, port, dip or None, dport,
                    N.fmt_ts(st), N.fmt_ts(en) if en else None, N.to_int(_get(r, idx, "bytes_up")),
                    N.to_int(_get(r, idx, "bytes_down")), N.norm_cell(_get(r, idx, "cell_id")) or None,
                    N.clean(_get(r, idx, "apn")) or None, classify(dip, dport) if (dip or dport) else None,
                    pub6 or None, N.ip6_prefix(pub6), sid, N.fmt_ts(sess_st) if (has_event and sess_st) else None,
                    lat, lon, N.clean(_get(r, idx, "rat")).upper() or None))
    if v6_only:
        rep.warn("ipv6_only", 0, f"{v6_only} row(s) have only an IPv6 address (no public IPv4) - they are matched by IPv6 "
                                 "address / /64 prefix in the IP lookup.")
    with db.tx() as conn:
        conn.executemany(
            "INSERT INTO ipdr (case_id, file_id, row_no, msisdn, imsi, imei, private_ip, public_ip, public_port, dest_ip, "
            "dest_port, start_ts, end_ts, bytes_up, bytes_down, cell_id, apn, service, public_ip6, ip6_prefix, session_id, "
            "session_start, lat, lon, rat) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            out,
        )
        # cells with coordinates become tower references for the case (map / location of IPDR sessions)
        inline = {}
        for row in out:
            if row[15] and row[22] is not None and row[23] is not None:
                inline.setdefault(row[15], (row[2], row[22], row[23]))
        known = {r[0] for r in conn.execute("SELECT cell_id FROM towers WHERE case_id=?", (case_id,))}
        conn.executemany("INSERT INTO towers (case_id, file_id, row_no, cell_id, lat, lon, address, operator) VALUES (?,?,?,?,?,?,?,?)",
                         [(case_id, file_id, rn, c, la, lo, None, "from IPDR") for c, (rn, la, lo) in inline.items() if c not in known])
    extra = {"subscribers": [{"msisdn": s, "sessions": c} for s, c in subs.most_common(50)],
             "date_range": [N.fmt_ts(min_ts) if min_ts else None, N.fmt_ts(max_ts) if max_ts else None],
             "ipdr": {"subscribers": len(subs), "events": len(out) if has_event else None,
                      "sessions": len(sessions) if sessions else len(out), "ipv6_only": v6_only, "cells": len(inline)}}
    return {"imported": len(out), "targets": [s for s, _ in subs.most_common() if s][:50], "extra": extra}


def _import_towers(case_id, file_id, data, idx, header_row, rep: Report, _target):
    out, seen = [], set()
    for i, r in enumerate(data):
        if not any(c.strip() for c in r):
            continue
        rn = _file_row(header_row, i)
        cell = N.norm_cell(_get(r, idx, "cell_id"))
        lat, lon = _latlon(r, idx)
        if not cell:
            rep.reject("Missing cell ID", rn)
            continue
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            rep.reject("Missing or invalid coordinates", rn)
            continue
        if cell in seen:
            rep.warn("duplicate_cell", rn, "Cell ID listed more than once - first occurrence used.")
            continue
        seen.add(cell)
        out.append((case_id, file_id, rn, cell, lat, lon, N.clean(_get(r, idx, "address")) or None,
                    N.clean(_get(r, idx, "azimuth")) or None, N.clean(_get(r, idx, "operator")) or None))
    with db.tx() as conn:
        # uploaded tower list takes precedence over coordinates inferred from CDR files
        conn.execute(f"DELETE FROM towers WHERE case_id=? AND cell_id IN ({','.join('?' * len(seen)) or 'NULL'})",
                     (case_id, *seen))
        conn.executemany("INSERT INTO towers (case_id, file_id, row_no, cell_id, lat, lon, address, azimuth, operator) "
                         "VALUES (?,?,?,?,?,?,?,?,?)", out)
    return {"imported": len(out), "targets": []}


def resolve_locations(case_id: int):
    """Fill CDR coordinates for the case.

    1. exact: from the case cell-site (tower) list
    2. approximate: from the PIN code / locality in the tower address (bundled offline table),
       only for cells that are not in the tower list. Always flagged via ``loc_approx``.
    """
    from . import geo_pin

    with db.tx() as conn:
        conn.execute(
            """UPDATE cdr SET
                 lat = (SELECT t.lat FROM towers t WHERE t.case_id=cdr.case_id AND t.cell_id=cdr.cell_first LIMIT 1),
                 lon = (SELECT t.lon FROM towers t WHERE t.case_id=cdr.case_id AND t.cell_id=cdr.cell_first LIMIT 1),
                 address = COALESCE(address, (SELECT t.address FROM towers t WHERE t.case_id=cdr.case_id AND t.cell_id=cdr.cell_first LIMIT 1)),
                 loc_approx = 0, loc_note = NULL
               WHERE case_id=? AND cell_first IS NOT NULL
                 AND EXISTS (SELECT 1 FROM towers t WHERE t.case_id=cdr.case_id AND t.cell_id=cdr.cell_first)""",
            (case_id,),
        )
        # exact positions whose tower reference was deleted -> forget them
        conn.execute(
            """UPDATE cdr SET lat=NULL, lon=NULL WHERE case_id=? AND loc_approx=0 AND lat IS NOT NULL
                 AND cell_first IS NOT NULL
                 AND NOT EXISTS (SELECT 1 FROM towers t WHERE t.case_id=cdr.case_id AND t.cell_id=cdr.cell_first)""",
            (case_id,),
        )
        # approximate positions from the address text
        addrs = conn.execute(
            "SELECT DISTINCT address FROM cdr WHERE case_id=? AND cell_first IS NOT NULL AND address IS NOT NULL "
            "AND (lat IS NULL OR loc_approx>0)", (case_id,)).fetchall()
        for (addr,) in addrs:
            hit = geo_pin.locate(addr)
            if hit:
                conn.execute(
                    "UPDATE cdr SET lat=?, lon=?, loc_approx=?, loc_note=? WHERE case_id=? AND address=? "
                    "AND cell_first IS NOT NULL AND (lat IS NULL OR loc_approx>0)",
                    (hit[0], hit[1], hit[2], hit[3], case_id, addr))
            else:
                conn.execute(
                    "UPDATE cdr SET lat=NULL, lon=NULL, loc_approx=0, loc_note=NULL WHERE case_id=? AND address=? "
                    "AND loc_approx>0", (case_id, addr))
    # refresh "unknown cell" information on CDR file reports
    for f in db.query("SELECT id, report_json FROM files WHERE case_id=? AND kind='cdr'", (case_id,)):
        rep = json.loads(f["report_json"] or "{}")
        if not rep:
            continue
        unk = db.query(
            "SELECT cell_first, COUNT(*) n, MIN(row_no) first_row FROM cdr WHERE file_id=? AND cell_first IS NOT NULL "
            "AND lat IS NULL GROUP BY cell_first ORDER BY n DESC", (f["id"],))
        rep["unknown_cells"] = [{"cell_id": u["cell_first"], "records": u["n"], "first_row": u["first_row"]} for u in unk]
        rep["approx_located"] = db.query_one(
            "SELECT COUNT(*) n FROM cdr WHERE file_id=? AND loc_approx>0", (f["id"],))["n"]
        db.execute("UPDATE files SET report_json=? WHERE id=?", (json.dumps(rep), f["id"]))


def backfill_locations():
    """Run at start-up: give approximate positions to CDRs imported by older versions."""
    for r in db.query("SELECT DISTINCT case_id FROM cdr WHERE lat IS NULL AND address IS NOT NULL AND cell_first IS NOT NULL"):
        try:
            resolve_locations(r["case_id"])
        except Exception:  # never block start-up
            pass
