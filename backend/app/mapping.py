"""Canonical field definitions, header synonyms and operator mapping profiles.

The importer is format-agnostic: every incoming column header is matched
against synonyms/patterns for the canonical fields below. Built-in operator
profiles (and user-saved profiles) give an exact operator-wise mapping when a
file's header signature matches.
"""
from __future__ import annotations

import json
import re

from . import db

# a single column holding "lat/long" (e.g. Airtel "First CGI Lat/Long": 26.553988/74.827298)
LATLON_RE = r"\blat(itude)?\b.*\b(lon|long|longitude|lng)\b"

# field -> (label, exact synonyms, regex patterns on normalised "words" header)
CDR_FIELDS: dict[str, tuple[str, list[str], list[str]]] = {
    "target_number": ("Target / own number", ["target no", "target number", "target", "msisdn", "a party", "a party number",
                       "a_party", "subscriber number", "own number", "party a", "suspect number", "mobile number"], [r"\btarget\b", r"\bmsisdn\b", r"\ba[ _]?party\b"]),
    "other_number": ("Other party (B party)", ["b party no", "b party", "b party number", "b_party", "other party", "other number",
                      "opposite party", "party b", "contact number", "other party number", "b number"], [r"\bb[ _]?party\b", r"\bother\b.*\b(party|number|no)\b", r"\bopposite\b"]),
    "calling_number": ("Calling number", ["calling party telephone number", "calling number", "calling no", "calling party",
                        "originating number", "caller", "from number", "a number"], [r"\bcalling\b", r"\boriginat", r"\bcaller\b"]),
    "called_number": ("Called number", ["called party telephone number", "called number", "called no", "called party",
                       "terminating number", "dialled number", "dialed number", "to number"], [r"\bcalled\b", r"\bdiall?ed\b", r"\bterminating number\b"]),
    "call_type": ("Call type / direction", ["call type", "call direction", "direction", "type", "event type", "usage type",
                   "call_type", "record type", "io"], [r"\bcall ?type\b", r"\bdirection\b", r"\bevent type\b"]),
    "service": ("Service (voice/SMS)", ["service", "service type", "bearer", "teleservice"], [r"^service\b"]),
    "datetime": ("Date & time", ["start date time", "date time", "datetime", "call start time", "timestamp", "start time",
                  "call datetime", "event time", "call start date time"], [r"date ?time", r"time ?stamp", r"\bstart\b.*\btime\b"]),
    "date": ("Date", ["date", "call date", "event date", "start date"], [r"\bdate\b"]),
    "time": ("Time", ["time", "call time", "event time of day", "start clock"], [r"\btime\b"]),
    "duration": ("Duration", ["dur s", "dur", "call duration", "duration", "duration hh mm ss", "duration sec", "duration seconds",
                  "call dur", "conversation time"], [r"\bdur(ation)?\b"]),
    "cell_first": ("First cell ID", ["first cell id", "first cell global id", "cell id", "cell global id", "cgi", "first cgi",
                    "cell", "first cell", "cellid", "cell_id", "a party cell id", "start cell id"], [r"\bfirst\b.*\bcell\b", r"\bcell ?(global )?id\b", r"\bcgi\b"]),
    "cell_last": ("Last cell ID", ["last cell id", "last cell global id", "last cgi", "last cell", "end cell id"], [r"\blast\b.*\bcell\b", r"\bend cell\b"]),
    "imei": ("IMEI", ["imei", "handset imei", "imei number", "device imei"], [r"\bimei\b"]),
    "imsi": ("IMSI", ["imsi", "sim imsi", "imsi number"], [r"\bimsi\b"]),
    "roaming": ("Roaming", ["roaming nw", "roaming circle", "roaming", "roaming network", "circle"], [r"\broaming\b"]),
    "lat": ("Latitude", ["lat", "latitude", "cell lat"], [r"\blat(itude)?\b"]),
    "lon": ("Longitude", ["long", "longitude", "lon", "lng", "cell long"], [r"\b(lon|long|longitude|lng)\b"]),
    "latlon": ("Latitude/Longitude (one column)", ["first cgi lat long", "lat long", "latitude longitude", "first cell lat long",
               "cgi lat long", "first bts lat long", "lat lon", "cell lat long"], [LATLON_RE]),
    "address": ("Cell address", ["first cell id address", "site address", "cell address", "address", "location", "first cell address",
                 "tower address", "bts address"], [r"\baddress\b", r"\blocation\b"]),
}

IP4 = r"\bip ?(v ?4|4)?\b"   # "ip", "ipv4", "ip4", "ip v4"
IP6 = r"\bip ?(v ?6|6)\b"
IPDR_FIELDS: dict[str, tuple[str, list[str], list[str]]] = {
    "msisdn": ("MSISDN / subscriber", ["msisdn", "mobile number", "subscriber", "subscriber number", "user id", "calling number",
                                      "msisdn userid", "msisdn user id", "mobile no", "mobile"], [r"\bmsisdn", r"\bsubscriber\b"]),
    "imsi": ("IMSI", ["imsi"], [r"\bimsi\b"]),
    "imei": ("IMEI", ["imei", "imei sv", "imeisv"], [r"\bimei"]),
    "private_ip": ("Private / source IP", ["private ip", "source ip", "src ip", "private ip address", "framed ip", "ue ip",
                    "source ip address", "source private ipv4", "source private ip", "private ipv4", "source private ip4"],
                   [r"\bprivate\b.*" + IP4, r"\b(source|src)\b.*\bip\b", r"\bframed\b"]),
    "public_ip": ("Public IP (NAT, IPv4)", ["public ip", "public ip address", "nat ip", "translated ip", "public_ip", "natted ip",
                   "source public ipv4", "source public ip4", "source public ip", "public ipv4", "public ip4"],
                  [r"\bpublic\b.*" + IP4, r"\bnat\b.*" + IP4, r"\btranslated\b.*" + IP4]),
    "public_ip6": ("Public IPv6", ["source public ipv6", "source public ip6", "public ipv6", "public ip6", "ipv6 address",
                    "source ipv6", "ue ipv6"], [r"\bpublic\b.*" + IP6, r"\b(source|ue)\b.*" + IP6]),
    "public_port": ("Public / source port", ["public port", "nat port", "translated port", "source port", "src port",
                     "public port start", "source public port"], [r"\bpublic\b.*\bport\b", r"\bnat\b.*\bport\b",
                                                                   r"\b(source|src)\b.*\bport\b"]),
    "dest_ip": ("Destination IP", ["destination ip", "dest ip", "dst ip", "destination ip address", "server ip", "remote ip",
                 "destination ip4", "destination ipv4", "dest ipv4"], [r"\b(destination|dest|dst)\b.*" + IP4, r"\bserver ip\b",
                                                                     r"\bremote ip\b"]),
    "dest_ip6": ("Destination IPv6", ["destination ip6", "destination ipv6", "dest ipv6", "dst ipv6"],
                 [r"\b(destination|dest|dst)\b.*" + IP6]),
    "dest_port": ("Destination port", ["destination port", "dest port", "dst port", "server port", "remote port"], [r"\b(destination|dest|dst)\b.*\bport\b"]),
    "start_ts": ("Session start", ["session start", "start time", "session start time", "start date time", "start datetime",
                  "begin time", "start"], [r"\bstart\b"]),
    "end_ts": ("Session end", ["session end", "end time", "session end time", "end date time", "stop time", "end"], [r"\b(end|stop)\b"]),
    "event_ts": ("Event / connection time", ["event start time", "event time", "event start", "flow start time", "flow time",
                  "record time", "event date time"], [r"\b(event|flow)\b.*\b(time|start)\b"]),
    "session_id": ("Session / charging ID", ["charging id", "session id", "charging identifier", "accounting session id",
                    "acct session id"], [r"\bcharging\b", r"\bsession id\b"]),
    "bytes_up": ("Uplink bytes", ["uplink volume bytes", "uplink", "bytes up", "upload bytes", "uplink volume", "data up",
                  "uplink vol"], [r"\bup ?link\b", r"\bupload\b"]),
    "bytes_down": ("Downlink bytes", ["downlink volume bytes", "downlink", "bytes down", "download bytes", "downlink volume",
                    "data down", "downlink vol"], [r"\bdown ?link\b", r"\bdownload\b"]),
    "cell_id": ("Cell ID", ["cell id", "cgi", "cell global id", "ecgi", "first cell id"], [r"\bcell id\b", r"\bcgi$", r"\becgi\b"]),
    "lat": ("Latitude", ["lat", "latitude", "cgi latitude", "cell latitude"], [r"\blat(itude)?\b"]),
    "lon": ("Longitude", ["long", "longitude", "lon", "lng", "cgi longitude", "cell longitude"], [r"\b(lon|long|longitude|lng)\b"]),
    "apn": ("APN", ["apn", "access point name"], [r"\bapn\b"]),
    "rat": ("Network (2G/3G/4G/5G)", ["2g 4g 5g", "2g 3g 4g", "2g 3g 4g 5g", "rat", "rat type", "network type", "technology"],
            [r"\b[2345]g\b.*\b[2345]g\b", r"\brat\b"]),
}

TOWER_FIELDS: dict[str, tuple[str, list[str], list[str]]] = {
    "cell_id": ("Cell ID", ["cell id", "cgi", "cell global id", "cellid", "cell_id", "site id"], [r"\bcell\b", r"\bcgi\b"]),
    "lat": ("Latitude", ["lat", "latitude"], [r"\blat(itude)?\b"]),
    "lon": ("Longitude", ["long", "longitude", "lon", "lng"], [r"\b(lon|long|longitude|lng)\b"]),
    "latlon": ("Latitude/Longitude (one column)", ["lat long", "latitude longitude", "lat lon"], [LATLON_RE]),
    "address": ("Address", ["site address", "address", "location", "site name", "bts address"], [r"\baddress\b", r"\blocation\b"]),
    "azimuth": ("Azimuth", ["azimuth", "azm", "bearing"], [r"\bazimuth\b"]),
    "operator": ("Operator", ["operator", "tsp", "network"], [r"\boperator\b"]),
}

# A tower dump (all subscribers seen on a cell/site in a time window) uses the same columns as a CDR.
FIELDS_BY_KIND = {"cdr": CDR_FIELDS, "ipdr": IPDR_FIELDS, "tower": TOWER_FIELDS, "towerdump": CDR_FIELDS}
KIND_LABELS = {"cdr": "CDR", "ipdr": "IPDR", "tower": "Cell-tower reference", "towerdump": "Tower dump"}

# Columns that look like phone-number/time fields but are network routing data - never auto-map them.
IGNORE_HEADER_RE = re.compile(r"\blrn\b|\bsms ?cent|\bswitch\b|\bmsc\b|\b(in|out) tg\b|\bforward|\bport in\b")

# What each optional field enables (used for "missing field" impact reporting)
FIELD_IMPACT = {
    "cdr": {
        "duration": "Call-duration statistics will be unavailable.",
        "cell_first": "Tower-location timeline and co-location analysis will be unavailable for this file.",
        "imei": "IMEI (handset) change detection will be unavailable for this file.",
        "imsi": "IMSI (SIM) change detection will be unavailable for this file.",
        "call_type": "Incoming/outgoing direction will be inferred from calling/called columns where possible.",
        "lat": "Coordinates must come from an uploaded cell-tower list.",
    },
    "ipdr": {
        "public_port": "IP+port correlation (CGNAT) not possible; matches will rely on IP and time only.",
        "end_ts": "Session end missing; sessions treated as instantaneous.",
        "dest_ip": "App / service usage indicators unavailable.",
        "imei": "Device correlation with CDR unavailable.",
        "cell_id": "Location of IP sessions unavailable.",
    },
    "tower": {"address": "Tower addresses will not be shown."},
    "towerdump": {
        "imei": "Handset matching across tower dumps will be unavailable.",
        "cell_first": "The cell/site of each record is unknown - dumps are compared per file only.",
    },
}

REQUIRED = {
    "cdr": [["datetime", "date"], ["other_number", "calling_number", "called_number"]],
    "ipdr": [["public_ip", "public_ip6", "private_ip"], ["start_ts", "event_ts"]],
    "tower": [["cell_id"], ["lat", "latlon"], ["lon", "latlon"]],
    "towerdump": [["datetime", "date"], ["target_number", "calling_number"]],
}

# Built-in operator-wise profiles: exact header -> field
BUILTIN_PROFILES = [
    {"name": "Operator A (Airtel-style CDR)", "kind": "cdr", "mapping": {
        "Target No": "target_number", "Call Type": "call_type", "B Party No": "other_number", "Date": "date", "Time": "time",
        "Dur(s)": "duration", "First Cell ID": "cell_first", "Last Cell ID": "cell_last", "First Cell ID Address": "address",
        "IMEI": "imei", "IMSI": "imsi", "Roaming Nw": "roaming"}},
    {"name": "Operator B (Jio-style CDR)", "kind": "cdr", "mapping": {
        "Calling Party Telephone Number": "calling_number", "Called Party Telephone Number": "called_number",
        "Call Date": "date", "Call Time": "time", "Call Duration": "duration", "First Cell Global Id": "cell_first",
        "Last Cell Global Id": "cell_last", "IMEI": "imei", "IMSI": "imsi", "Call Type": "call_type", "Roaming Circle": "roaming"}},
    {"name": "Operator C (Vi-style CDR, Excel)", "kind": "cdr", "mapping": {
        "MSISDN": "target_number", "OTHER PARTY": "other_number", "CALL DIRECTION": "call_type",
        "START DATE TIME": "datetime", "DURATION (HH:MM:SS)": "duration", "CELL ID": "cell_first", "SITE ADDRESS": "address",
        "LAT": "lat", "LONG": "lon", "HANDSET IMEI": "imei", "SIM IMSI": "imsi", "SERVICE": "service"}},
    {"name": "Operator B (IPDR / CGNAT)", "kind": "ipdr", "mapping": {
        "MSISDN": "msisdn", "IMSI": "imsi", "IMEI": "imei", "PRIVATE IP": "private_ip", "PUBLIC IP": "public_ip",
        "PUBLIC PORT": "public_port", "DESTINATION IP": "dest_ip", "DESTINATION PORT": "dest_port",
        "SESSION START": "start_ts", "SESSION END": "end_ts", "UPLINK VOLUME(BYTES)": "bytes_up",
        "DOWNLINK VOLUME(BYTES)": "bytes_down", "CELL ID": "cell_id", "APN": "apn"}},
    {"name": "LEA portal CDR (Indian TSP format)", "kind": "cdr", "mapping": {
        "Target / A Party Number": "target_number", "Call Type (In/Out)": "call_type", "B Party Number": "other_number",
        "Call Date": "date", "Call Time": "time", "Call Duration": "duration", "First BTS Location-Address": "address",
        "First Cell ID": "cell_first", "Last Cell ID": "cell_last", "Service Type (Voice/SMS)": "service", "IMEI": "imei",
        "IMSI": "imsi", "Roaming Circle Name": "roaming"}},
    {"name": "Airtel IPDR (LEA portal format)", "kind": "ipdr", "mapping": {
        "MSISDN_userID": "msisdn", "IMEI": "imei", "IMSI": "imsi", "Downlink_Vol": "bytes_down", "Uplink_Vol": "bytes_up",
        "Event_Start_Time": "event_ts", "Session_Start_Time": "start_ts", "Session_End_Time": "end_ts",
        "Source_Public_IPv4": "public_ip", "Source_Public_IPv6": "public_ip6", "Source_Public_Port": "public_port",
        "Destination_IP4": "dest_ip", "Destination_IP6": "dest_ip6", "Destination_Port": "dest_port",
        "Source_Private_IPV4": "private_ip", "Charging_ID": "session_id", "Access_Point_Name": "apn", "2g/4g/5g": "rat",
        "CGI Latitude": "lat", "CGI Longitude": "lon", "CGI": "cell_id"}},
    {"name": "Airtel GPRS / IPDR sessions (IP or IPv6 request)", "kind": "ipdr", "mapping": {
        "Mobile No.": "msisdn", "IP Address": "private_ip", "IMEI": "imei", "IMSI": "imsi", "Downlink Vol": "bytes_down",
        "Uplink Vol": "bytes_up", "Session Start Time": "start_ts", "Session End Time": "end_ts", "2g/4g/5g": "rat",
        "IP": "public_ip", "CGI Latitude": "lat", "CGI Longitude": "lon", "CGI": "cell_id"}},
    {"name": "Cell-tower list (generic)", "kind": "tower", "mapping": {
        "Cell ID": "cell_id", "Latitude": "lat", "Longitude": "lon", "Site Address": "address", "Azimuth": "azimuth",
        "Operator": "operator"}},
]


def norm_header(h) -> str:
    s = str(h or "").strip().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _field_score(h: str, syns: list[str], pats: list[str]) -> int:
    if not h:
        return 0
    if h in syns:
        return 100
    compact = h.replace(" ", "")
    if compact in [s.replace(" ", "") for s in syns]:
        return 95
    for p in pats:
        if re.search(p, h):
            return 50
    return 0


def auto_map(headers: list[str], kind: str) -> dict[str, str]:
    """Return {header: field} using synonyms/patterns. Each field used at most once."""
    fields = FIELDS_BY_KIND[kind]
    candidates = []
    for idx, raw in enumerate(headers):
        h = norm_header(raw)
        if IGNORE_HEADER_RE.search(h):
            continue
        both = bool(re.search(LATLON_RE, h))
        for f, (_, syns, pats) in fields.items():
            if both and f in ("lat", "lon"):
                continue  # a combined "Lat/Long" column is never just latitude or longitude
            if f == "latlon" and re.search(r"\blast\b", h):
                continue  # use the first-cell position
            sc = _field_score(h, syns, pats)
            if sc:
                candidates.append((sc, -idx, raw, f))
    candidates.sort(reverse=True)
    used_f, used_h, mapping = set(), set(), {}
    for sc, _, raw, f in candidates:
        if f in used_f or raw in used_h:
            continue
        # avoid mapping "Date" alone to datetime or a generic "time" header that is really the datetime
        mapping[raw] = f
        used_f.add(f)
        used_h.add(raw)
    # If a datetime column was found, a separate "date"/"time" mapping is redundant only if they are the same column
    return mapping


def header_score(row: list[str]) -> int:
    """How many cells look like known headers (any kind) - used for header-row detection."""
    score = 0
    for cell in row:
        h = norm_header(cell)
        if not h or len(h) > 60:
            continue
        for fields in FIELDS_BY_KIND.values():
            if any(_field_score(h, syns, []) >= 95 for _, syns, _ in fields.values()):
                score += 1
                break
    return score


def guess_kind(headers: list[str]) -> str:
    hs = [norm_header(h) for h in headers]
    joined = " | ".join(hs)
    if re.search(r"\bpublic\b.*\bip ?(v ?[46]|[46])?\b|\bnat\b.*\bip\b|\bdestination\b.*\bip ?(v ?[46]|[46])?\b|\bprivate ipv?4?\b|"
                 r"\bsource ip\b|\bcharging id\b|\baccess point name\b|\bapn\b", joined):
        return "ipdr"
    has_ll = any(h in ("lat", "latitude") for h in hs) and any(h in ("long", "longitude", "lon", "lng") for h in hs)
    has_party = re.search(r"party|calling|called|msisdn|target|other", joined)
    has_time = re.search(r"date|time", joined)
    if has_ll and not (has_party and has_time):
        return "tower"
    return "cdr"


def all_profiles() -> list[dict]:
    saved = db.query("SELECT name, kind, mapping_json FROM mapping_profiles ORDER BY name")
    return BUILTIN_PROFILES + [
        {"name": r["name"], "kind": r["kind"], "mapping": json.loads(r["mapping_json"]), "custom": True} for r in saved
    ]


def match_profile(headers: list[str]) -> dict | None:
    hset = {str(h).strip() for h in headers}
    best, best_ratio = None, 0.0
    for p in all_profiles():
        keys = list(p["mapping"].keys())
        if not keys:
            continue
        ratio = sum(1 for k in keys if k in hset) / len(keys)
        if ratio > best_ratio:
            best, best_ratio = p, ratio
    if best and best_ratio >= 0.85:
        return best
    return None


def missing_required(mapping: dict[str, str], kind: str) -> list[str]:
    present = set(mapping.values())
    missing = []
    for group in REQUIRED[kind]:
        if not any(g in present for g in group):
            labels = [FIELDS_BY_KIND[kind][g][0] for g in group]
            missing.append(" or ".join(labels))
    if kind == "cdr" and "datetime" not in present and "date" in present and "time" not in present:
        pass  # date-only is acceptable (time defaults to 00:00:00) - reported as a warning
    return missing


def field_options(kind: str) -> list[dict]:
    return [{"field": f, "label": v[0]} for f, v in FIELDS_BY_KIND[kind].items()]
