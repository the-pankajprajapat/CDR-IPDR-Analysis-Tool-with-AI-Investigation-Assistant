"""Value-level normalisation for telecom records."""
from __future__ import annotations

import ipaddress
from functools import lru_cache
import re
from datetime import datetime, timedelta

# TRAI headers: "AX-EBILLS", plus the newer category suffix "-P/-S/-T/-G" (e.g. "VK-BNKALT-T", "AD-549876-S")
SENDER_ID_RE = re.compile(r"^[A-Z]{2}-[A-Z0-9]{3,9}(-[A-Z])?$")

DT_FORMATS = [
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S",
    "%d/%m/%Y %H:%M:%S", "%d-%m-%Y %H:%M:%S", "%d.%m.%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M",
    "%d-%b-%Y %H:%M:%S", "%d-%b-%y %H:%M:%S", "%d %b %Y %H:%M:%S", "%d/%m/%y %H:%M:%S", "%d-%m-%y %H:%M:%S",
    "%Y%m%d%H%M%S", "%d/%m/%Y %I:%M:%S %p", "%d-%m-%Y %I:%M:%S %p", "%Y-%m-%d %I:%M:%S %p",
]
DATE_FORMATS = ["%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d.%m.%Y", "%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%d/%m/%y",
                "%d-%m-%y", "%Y/%m/%d", "%Y%m%d"]
TIME_FORMATS = ["%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p", "%H%M%S"]


def clean(v) -> str:
    if v is None:
        return ""
    s = str(v).strip()
    # LEA/portal exports prefix values with an apostrophe (Excel "text" marker): '9198..., '4058...'
    if s.startswith("'"):
        s = s[1:-1] if s.endswith("'") and len(s) > 1 else s[1:]
        s = s.strip()
    elif len(s) > 1 and s[0] == s[-1] == '"':
        s = s[1:-1].strip()
    if s.lower() in ("nan", "none", "null", "n/a", "na", "-", "--", "nil"):
        return ""
    if re.fullmatch(r"\d+\.0", s):  # numbers read from Excel as floats
        s = s[:-2]
    return s


def norm_number(v) -> tuple[str, str]:
    """Return (normalised, kind) where kind in mobile|landline|sender_id|short_code|international|invalid|empty."""
    s = clean(v)
    if not s:
        return "", "empty"
    up = s.upper().replace(" ", "")
    if SENDER_ID_RE.match(up) or (re.fullmatch(r"[A-Z]{4,11}", up) is not None):
        return up, "sender_id"
    if re.search(r"[A-Za-z]", s):
        return s, "invalid"
    digits = re.sub(r"\D", "", s)
    if s.startswith("+") and not digits.startswith("91"):
        return "+" + digits, "international"
    if digits.startswith("0091"):
        digits = digits[4:]
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10:
        return digits, "mobile" if digits[0] in "6789" else "landline"
    if 3 <= len(digits) <= 6:
        return digits, "short_code"
    if len(digits) > 12:
        return digits, "international"
    return digits, "invalid"


def _excel_serial(s: str):
    try:
        f = float(s)
    except ValueError:
        return None
    if 20000 < f < 80000:
        return datetime(1899, 12, 30) + timedelta(days=f)
    return None


_last_fmt = [None]


@lru_cache(maxsize=262144)
def _parse_dt_str(dt_s: str) -> datetime | None:
    """Parse one timestamp string. The format that worked last time is tried first (a file uses one format),
    and repeated values (session start/end on every event row) are cached."""
    dt_s = re.sub(r"\.\d+$", "", dt_s)  # drop fractional seconds
    f0 = _last_fmt[0]
    if f0:
        try:
            return datetime.strptime(dt_s, f0)
        except ValueError:
            pass
    for f in (*DT_FORMATS, *DATE_FORMATS):
        if f == f0:
            continue
        try:
            d = datetime.strptime(dt_s, f)
            _last_fmt[0] = f
            return d
        except ValueError:
            pass
    return _excel_serial(dt_s)


def parse_datetime(dt_val=None, date_val=None, time_val=None) -> datetime | None:
    dt_s = clean(dt_val)
    if dt_s:
        return _parse_dt_str(dt_s)
    d_s, t_s = clean(date_val), clean(time_val)
    if not d_s:
        return None
    d_s = re.sub(r" 00:00:00$", "", d_s)
    d = None
    for f in DATE_FORMATS:
        try:
            d = datetime.strptime(d_s, f)
            break
        except ValueError:
            pass
    if d is None:
        d = _excel_serial(d_s)
        if d is None:
            # maybe the "date" column actually holds a full timestamp
            for f in DT_FORMATS:
                try:
                    return datetime.strptime(d_s, f)
                except ValueError:
                    pass
            return None
    if not t_s:
        return d
    t_s = re.sub(r"\.\d+$", "", t_s)
    if re.fullmatch(r"0?\.\d+", t_s):  # Excel fraction of day
        return d + timedelta(seconds=round(float(t_s) * 86400))
    for f in TIME_FORMATS:
        try:
            t = datetime.strptime(t_s, f)
            return d.replace(hour=t.hour, minute=t.minute, second=t.second)
        except ValueError:
            pass
    m = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", t_s)
    if m:
        return d.replace(hour=int(m.group(1)) % 24, minute=int(m.group(2)), second=int(m.group(3) or 0))
    return None


def parse_duration(v) -> int | None:
    s = clean(v)
    if not s:
        return None
    if re.fullmatch(r"-?\d+(\.\d+)?", s):
        return int(round(float(s)))
    m = re.fullmatch(r"(\d+):(\d{1,2}):(\d{1,2})", s)
    if m:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
    m = re.fullmatch(r"(\d+):(\d{1,2})", s)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    m = re.fullmatch(r"(?:(\d+)\s*h)?\s*(?:(\d+)\s*m(?:in)?)?\s*(?:(\d+)\s*s(?:ec)?)?", s.lower())
    if m and any(m.groups()):
        return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)
    return None


IN_TOKENS = ("in", "incoming", "mtc", "mt", "terminating", "terminated", "sms-mt", "smt", "sms in", "incoming sms",
             "inc", "received", "mt-sms", "sms_mt", "a_in", "call_in", "voice_in")
OUT_TOKENS = ("out", "outgoing", "moc", "mo", "originating", "originated", "sms-mo", "smo", "sms out", "outgoing sms",
              "og", "dialled", "mo-sms", "sms_mo", "call_out", "voice_out")


def norm_direction(v) -> str | None:
    s = clean(v).lower()
    if not s:
        return None
    s = re.sub(r"[-_ ]?(cc|cf|conf)$", "", s) or s  # e.g. OUT-CC / IN-CC (conference / forwarded legs)
    if s in IN_TOKENS or s.startswith(("incom", "mtc", "mt ", "mt-", "mt_")) or s.endswith(("_in", "-mt", " in", " mt")):
        return "IN"
    if s in OUT_TOKENS or s.startswith(("outg", "moc", "mo ", "mo-", "mo_")) or s.endswith(("_out", "-mo", " out", " mo")):
        return "OUT"
    return None


def norm_service(call_type_val=None, service_val=None) -> str:
    sv = clean(service_val).lower()
    if sv in ("a2p", "p2p", "mms", "sms-mo", "sms-mt", "a2p sms", "p2p sms", "ussd"):
        return "SMS"
    s = (sv + " " + clean(call_type_val)).lower()
    if "sms" in s or s.strip() in ("smt", "smo") or " smt" in s or " smo" in s:
        return "SMS"
    if any(k in s for k in ("gprs", "data", "internet", "volte data")):
        return "DATA"
    return "VOICE"


def norm_cell(v) -> str:
    s = clean(v).upper().replace(" ", "")
    # placeholders / incomplete global IDs such as "-", "---", "NA", "404-70--" carry no location
    if not re.search(r"[0-9A-Z]", s) or s in ("NA", "N/A", "NULL", "NONE") or s.endswith("-") or "--" in s:
        return ""
    return s


def split_latlon(v):
    """'26.553988/74.827298' or '26.55,74.82' -> (lat, lon); None if not a valid pair."""
    m = re.match(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[/,;| ]\s*(-?\d{1,3}(?:\.\d+)?)\s*$", clean(v))
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    return lat, lon


def norm_ip(v) -> str:
    """IPv4 (optionally 'ip:port') -> 'a.b.c.d'; IPv6 (optionally '[v6]:port') -> compressed form ('2401:4900::1')."""
    s = clean(v)
    m = re.match(r"^\s*(\d{1,3}(?:\.\d{1,3}){3})(?::(\d+))?", s)
    if m:
        return m.group(1)
    if ":" in s:
        v6 = s.strip("[]").split("]")[0].split("/")[0].split("%")[0]
        try:
            return ipaddress.IPv6Address(v6).compressed
        except ValueError:
            pass
    return s


def ip6_prefix(v6: str | None) -> str | None:
    """The /64 network of an IPv6 address - mobile operators give each subscriber session its own /64."""
    if not v6:
        return None
    try:
        return str(ipaddress.IPv6Network(f"{v6}/64", strict=False))
    except ValueError:
        return None


def is_ipv6(v: str | None) -> bool:
    return bool(v) and ":" in v and _try6(v)


def _try6(v: str) -> bool:
    try:
        ipaddress.IPv6Address(v.strip("[]"))
        return True
    except ValueError:
        return False


def to_int(v) -> int | None:
    s = clean(v)
    if not s:
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def to_float(v) -> float | None:
    s = clean(v)
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def fmt_ts(d: datetime) -> str:
    return d.strftime("%Y-%m-%d %H:%M:%S")
