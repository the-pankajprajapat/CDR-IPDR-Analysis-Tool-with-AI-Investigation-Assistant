"""Natural-language parsing for investigator questions (English, Hindi, Hinglish).

Deterministic and offline: questions are normalised (Hindi -> English keywords),
entities are extracted (phone numbers, suspect labels/names, IPs, ports, dates,
times, top-N) and an intent is selected by keyword rules.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

DEVANAGARI = re.compile(r"[\u0900-\u097F]")
HI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

# ordered: longer phrases first
HINDI_MAP = [
    ("सबसे ज़्यादा", " most "), ("सबसे ज्यादा", " most "), ("सबसे अधिक", " most "), ("ज़्यादा", " most "),
    ("ज्यादा", " most "), ("अधिक", " most "), ("बार-बार", " repeated "), ("बार बार", " repeated "),
    ("कितनी बार", " how many "), ("कितने", " how many "), ("कितनी", " how many "),
    ("संपर्कों", " contacts "), ("संपर्क", " contacts "), ("कॉन्टैक्ट", " contacts "),
    ("कॉल्स", " calls "), ("कॉल", " calls "), ("बातचीत", " calls "), ("बात", " calls "),
    ("नंबरों", " numbers "), ("नंबर", " number "), ("सामान्य", " common "), ("कॉमन", " common "),
    ("साझा", " common "), ("आम", " common "), ("के बीच", " between "), ("बीच", " between "),
    ("स्विच ऑफ", " switched off "), ("बंद", " switched off "),
    ("असामान्य", " unusual "), ("संदिग्ध गतिविधि", " unusual "), ("पैटर्न", " pattern "),
    ("संदिग्धों", " suspects "), ("संदिग्ध", " suspect "), ("आरोपी", " suspect "),
    ("रात", " night "), ("टावरों", " towers "), ("टावर", " tower "), ("डंप", " dump "), ("मौजूद", " present "), ("घटनास्थल", " scene "), ("टॉवर", " tower "),
    ("लोकेशन", " location "), ("स्थान", " location "), ("जगह", " location "), ("कहाँ", " where "), ("कहां", " where "),
    ("आईएमईआई", " imei "), ("हैंडसेट", " handset "), ("मोबाइल फोन", " handset "), ("डिवाइस", " device "),
    ("सिम", " sim "), ("बदलाव", " change "), ("बदला", " change "), ("बदली", " change "), ("बदल", " change "),
    ("सारांश", " summary "), ("संक्षेप", " summary "), ("पहला", " first "), ("पहली", " first "),
    ("आखिरी", " last "), ("अंतिम", " last "), ("एक साथ", " together "), ("साथ", " together "),
    ("इंटरनेट", " internet "), ("ऐप्स", " apps "), ("ऐप", " app "), ("आईपी", " ip "), ("पोर्ट", " port "),
    ("नेटवर्क", " network "), ("ग्राफ", " graph "), ("समझाओ", " explain "), ("समझाएं", " explain "),
    ("मदद", " help "), ("कौन", " who "), ("किसने", " who "), ("किससे", " who "),
    ("जनवरी", " january "), ("फरवरी", " february "), ("मार्च", " march "), ("अप्रैल", " april "),
    ("मई", " may "), ("जून", " june "), ("जुलाई", " july "), ("अगस्त", " august "), ("सितंबर", " september "),
    ("अक्टूबर", " october "), ("नवंबर", " november "), ("दिसंबर", " december "),
    ("के बाद", " after "), ("बाद", " after "), ("से पहले", " before "), ("पहले", " before "),
    ("घटना", " incident "), ("वारदात", " incident "), ("सुबह", " am "), ("शाम", " pm "), ("दोपहर", " pm "), ("बजे", " oclock "),
    ("से", " from "), ("तक", " to "), ("और", " and "), ("या", " or "), ("दिन", " day "), ("समय", " time "),
]
HINDI_STOP = ["दिखाओ", "दिखाएं", "दिखाइए", "बताओ", "बताएं", "बताइए", "क्या", "हैं", "है", "का", "की", "के", "में",
              "को", "ने", "था", "थे", "थी", "पर", "वाले", "वाला", "कर", "किया", "गए", "गई", "गया", "लिए"]
HINGLISH = [
    (r"\bsabse (zyada|jyada|jada|adhik)\b", " most "), (r"\b(zyada|jyada)\b", " most "), (r"\bbaat\b", " calls "),
    (r"\braat\b", " night "), (r"\b(beech|bich)\b", " between "), (r"\bkitni baar\b", " how many "),
    (r"\b(kaun|kon|kisne|kisn[ea])\b", " who "), (r"\b(use|istemal|upyog) (kiya|kiye|ki|karta|karti|kar raha)\b", " used "), (r"\b(kahan|kaha)\b", " where "), (r"\b(badla|badli|badal)\b", " change "),
    (r"\b(dikhao|batao|bataiye|dikhaiye)\b", " show "), (r"\bsath\b", " together "), (r"\baam\b", " common "),
]
HINGLISH_MARKERS = re.compile(r"\b(sabse|zyada|jyada|baat|raat|beech|kitni|kaun|kisne|kahan|dikhao|batao|kiya|kiye|ka|ki|ke|mein|se|ne|hai)\b")

MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                           "september", "october", "november", "december"])}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
MONTHS["sept"] = 9
MON_RE = "|".join(sorted(MONTHS, key=len, reverse=True))

PHONE_RE = re.compile(r"(?<![\d.])(?:\+?91[\s-]?|0)?([6-9]\d{4}[\s-]?\d{5})(?![\d.])")
IP_RE = re.compile(r"(?<![\d.])((?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3})(?::(\d{1,5}))?(?![\d.])")
IP6_RE = re.compile(r"(?<![0-9a-f:])\[?([0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7})\]?(?![0-9a-f:])", re.I)


def _valid6(v: str) -> bool:
    import ipaddress
    try:
        ipaddress.IPv6Address(v)
        return v.count(":") >= 2 and not re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", v)
    except ValueError:
        return False
PORT_RE = re.compile(r"\bport\s*(?:no\.?|number)?\s*[:#]?\s*(\d{1,5})\b")


@dataclass
class Parsed:
    raw: str
    text: str
    lang: str
    numbers: list[str] = field(default_factory=list)
    parties: list[str] = field(default_factory=list)  # suspects/targets + numbers, in mention order
    all_suspects: bool = False
    ips: list[str] = field(default_factory=list)
    port: int | None = None
    start: str | None = None
    end: str | None = None
    tod: tuple[str, str] | None = None
    point_time: str | None = None
    top_n: int | None = None
    intent: str = "unknown"
    sort_by: str = "count"
    notes: list[str] = field(default_factory=list)

    def describe(self) -> dict:
        return {"intent": self.intent, "parties": self.parties, "ips": self.ips, "port": self.port,
                "start": self.start, "end": self.end, "time_of_day": self.tod, "top_n": self.top_n, "lang": self.lang}


def normalise(q: str) -> tuple[str, str]:
    raw = q.strip()
    lang = "hi" if DEVANAGARI.search(raw) else "en"
    t = raw.translate(HI_DIGITS)
    # "रात 10 बजे" -> "10 pm" style handled after mapping using the 'night' context
    for hi, en in HINDI_MAP:
        t = t.replace(hi, en)
    for w in HINDI_STOP:
        t = re.sub(rf"(?<![\u0900-\u097F]){w}(?![\u0900-\u097F])", " ", t)
    t = t.lower()
    if lang == "en" and len(HINGLISH_MARKERS.findall(t)) >= 2:
        lang = "hi"
    for pat, rep in HINGLISH:
        t = re.sub(pat, rep, t)
    t = t.replace("’", "'").replace("o'clock", " oclock ")
    t = re.sub(r"[?!,;]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t, lang


def _norm_phone(s: str) -> str:
    return re.sub(r"\D", "", s)[-10:]


# ---------------------------------------------------------------------------
# Date / time extraction
# ---------------------------------------------------------------------------
TIME_RE = re.compile(
    r"(?<![\d:/.-])(\d{1,2})(?::(\d{2}))?(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.|hrs|hours|h|oclock)?(?![\d/.-])")


def _extract_dates(t: str, default_year: int) -> list[tuple[int, int, datetime, bool]]:
    """Return list of (start_pos, end_pos, date, has_time) for date expressions."""
    found = []
    for m in re.finditer(r"\b(\d{4})-(\d{1,2})-(\d{1,2})(?:[ t](\d{1,2}):(\d{2})(?::(\d{2}))?)?\b", t):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            dt = datetime(y, mo, d, int(m.group(4) or 0), int(m.group(5) or 0), int(m.group(6) or 0))
            found.append((m.start(), m.end(), dt, m.group(4) is not None))
        except ValueError:
            pass
    for m in re.finditer(r"\b(\d{1,2})[/.-](\d{1,2})(?:[/.-](\d{2,4}))?\b", t):
        if any(s <= m.start() < e for s, e, _, _ in found):
            continue
        d, mo = int(m.group(1)), int(m.group(2))
        y = int(m.group(3)) if m.group(3) else default_year
        y = y + 2000 if y < 100 else y
        try:
            found.append((m.start(), m.end(), datetime(y, mo, d), False))
        except ValueError:
            pass
    for m in re.finditer(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?({MON_RE})\b\.?(?:\s*,?\s*(\d{{4}}))?", t):
        if any(s <= m.start() < e for s, e, _, _ in found):
            continue
        try:
            found.append((m.start(), m.end(), datetime(int(m.group(3) or default_year), MONTHS[m.group(2)], int(m.group(1))), False))
        except ValueError:
            pass
    for m in re.finditer(rf"\b({MON_RE})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:\s*,?\s*(\d{{4}}))?", t):
        if any(s <= m.start() < e for s, e, _, _ in found):
            continue
        try:
            found.append((m.start(), m.end(), datetime(int(m.group(3) or default_year), MONTHS[m.group(1)], int(m.group(2))), False))
        except ValueError:
            pass
    found.sort(key=lambda x: x[0])
    return found


def _extract_times(t: str, night_ctx: bool, blocked: list[tuple[int, int]]) -> list[tuple[int, int, int, int]]:
    """Return list of (pos, hour, minute, second)."""
    out = []
    t2 = t.replace("midnight", " 00:00 ").replace("noon", " 12:00 ")
    for m in TIME_RE.finditer(t2):
        if any(s <= m.start() < e for s, e in blocked):
            continue
        h, mi, se, suf = int(m.group(1)), m.group(2), m.group(3), (m.group(4) or "").replace(".", "")
        if mi is None and not suf:
            continue  # bare number - not a time
        if h > 23 or (mi and int(mi) > 59):
            continue
        if suf in ("pm",) and h < 12:
            h += 12
        elif suf in ("am",) and h == 12:
            h = 0
        elif suf == "oclock" and night_ctx:
            if 6 <= h <= 11:
                h += 12
            elif h == 12:
                h = 0
        out.append((m.start(), h, int(mi or 0), int(se or 0)))
    return out


def extract_window(p: Parsed, default_year: int):
    t = p.text
    # avoid phone numbers / IPs being read as times or dates
    masked = PHONE_RE.sub(lambda m: "#" * len(m.group(0)), t)
    masked = IP_RE.sub(lambda m: "#" * len(m.group(0)), masked)
    masked = IP6_RE.sub(lambda m: "#" * len(m.group(0)) if _valid6(m.group(1)) else m.group(0), masked)
    masked = re.sub(r"\b(top|last|first)\s+\d+\b", lambda m: "#" * len(m.group(0)), masked)
    masked = re.sub(r"\bs\s?-?\d\b", lambda m: "#" * len(m.group(0)), masked)
    dates = _extract_dates(masked, default_year)
    night_ctx = "night" in t or "raat" in t
    times = _extract_times(masked, night_ctx, [(s, e) for s, e, _, _ in dates])
    full = [d for d in dates if d[3]]
    plain = [d for d in dates if not d[3]]
    fmt = "%Y-%m-%d %H:%M:%S"

    if len(full) >= 2:
        p.start, p.end = full[0][2].strftime(fmt), full[1][2].strftime(fmt)
    elif len(full) == 1 and not times:
        c = full[0][2]
        p.point_time = c.strftime(fmt)
        p.start, p.end = (c - timedelta(minutes=30)).strftime(fmt), (c + timedelta(minutes=30)).strftime(fmt)
    elif plain and times:
        d = plain[0][2]
        if len(times) >= 2:
            a = d.replace(hour=times[0][1], minute=times[0][2], second=times[0][3])
            d2 = plain[1][2] if len(plain) >= 2 else d
            b = d2.replace(hour=times[1][1], minute=times[1][2], second=times[1][3] or 59)
            if b < a:
                b += timedelta(days=1)
            p.start, p.end = a.strftime(fmt), b.strftime(fmt)
        else:
            c = d.replace(hour=times[0][1], minute=times[0][2], second=times[0][3])
            if re.search(r"\b(after|since|from)\b", t) and not re.search(r"\b(at|around|near)\b", t):
                p.start = c.strftime(fmt)
            elif re.search(r"\b(before|until|till)\b", t):
                p.end = c.strftime(fmt)
            else:
                p.point_time = c.strftime(fmt)
                p.start, p.end = (c - timedelta(minutes=30)).strftime(fmt), (c + timedelta(minutes=30)).strftime(fmt)
    elif len(plain) >= 2:
        p.start = plain[0][2].strftime(fmt)
        p.end = plain[1][2].replace(hour=23, minute=59, second=59).strftime(fmt)
    elif len(plain) == 1:
        d = plain[0][2]
        if re.search(r"\b(after|since)\b", t):
            p.start = (d + timedelta(days=1)).strftime(fmt) if "after" in t else d.strftime(fmt)
        elif re.search(r"\b(before|until|till)\b", t):
            p.end = d.strftime(fmt)
        elif night_ctx:
            p.start = d.replace(hour=20).strftime(fmt)
            p.end = (d + timedelta(days=1)).replace(hour=6).strftime(fmt)
            p.notes.append("night_of")
        else:
            p.start = d.strftime(fmt)
            p.end = d.replace(hour=23, minute=59, second=59).strftime(fmt)
    elif len(times) >= 2:
        p.tod = (f"{times[0][1]:02d}:{times[0][2]:02d}", f"{times[1][1]:02d}:{times[1][2]:02d}")


# ---------------------------------------------------------------------------
# Main parse
# ---------------------------------------------------------------------------
INTENT_RULES = [
    ("guilt", r"\b(guilty|culprit|criminal|who did (it|this|the (crime|robbery|theft|murder))|who committed|committed the|is \w+ (the )?(accused|thief|robber|offender)|should \w+ be arrested|arrest)\b|दोषी|अपराधी"),
    ("help", r"\b(help|what can you|how to use|capabilities)\b"),
    ("towerdump", r"\btower ?-?dumps?\b|\bdumps?\b|\b(at|on|near) the (crime )?(scene|spot)\b|\bpresent (at|on|near)\b|\bscene of (crime|offen[cs]e)\b"),
    ("explain_network", r"\bexplain\b.*\b(network|graph|link chart)\b|\b(network|graph)\b.*\bexplain\b"),
    ("explain_activity", r"\bexplain\b.*\b(chart|hourly|activity|timeline|histogram)\b"),
    ("devices", r"\b(imei|imsi|handset|device|sim (change|swap|card)|sims?\b.*\bchange|changed (the )?(sim|phone|handset)|phone change|new phone)"),
    ("colocation", r"\b(together|co-?locat\w*|same (location|tower|place|area|site)|meet|met|meeting|near each other|nearby each other)\b"),
    ("common", r"\b(common|shared|mutual|in common|both (called|contacted)|link(s|ed)? between .* (and|&) .* (number|contact))\b"),
    ("gaps", r"\b(switch(ed)? off|switched-off|inactive|silent|gap|gaps|no activity|offline)\b"),
    ("risk_rank", r"\b(most|least|more|less|highest|lowest|rank|ranking|compare)\b.{0,35}\b(suspicious|risky|risk|anomal\w*|suspect\w*)\b|\b(suspicious|risky|risk)\b.{0,35}\b(most|least|more|less|highest|lowest|rank|ranking)\b"),
    ("unusual", r"\b(unusual|suspicious|anomal\w*|strange|abnormal|pattern|patterns|odd)\b"),
    ("ip", r"\b(ip|ipdr|public ip|port|cgnat|nat)\b"),
    ("apps", r"\b(app|apps|application|whatsapp|telegram|internet|data usage|service usage|services|vpn|browsing|social media)\b"),
    ("location", r"\b(tower|towers|location|locations|where|cell|cells|movement|moved|map|route|travel\w*|visited|site)\b"),
    ("night", r"\b(night|late hours|late-night|nocturnal)\b"),
    ("first_last", r"\b(first|last|earliest|latest|most recent)\b.*\b(call|calls|contact|communication|sms|record|seen|interaction)\b|\b(first|last) (time|seen)\b"),
    ("summary", r"\b(summary|summari[sz]e|overview|profile|brief|case status|key findings|findings)\b"),
    ("top", r"\b(top|frequent|most|maximum|highest|max|often|regular|frequently|main|important)\b.*\b(contact|contacts|number|numbers|called|call|calls|talk\w*|sms|person|people)\b|\bwho (did|does)? ?\w* (call|talk|contact)\w* (the )?most\b"),
    ("between", r"\b(between|with)\b|\bhow many (calls|times)\b"),
    ("window", r"\b(calls?|records?|communications?|sms|activity|contacts?)\b"),
]


def parse(question: str, suspects: list[dict], target_numbers: list[str], default_year: int) -> Parsed:
    text, lang = normalise(question)
    p = Parsed(raw=question, text=text, lang=lang)

    # IPs / port first so their digits are not mistaken for phone numbers
    for m in IP6_RE.finditer(text):
        if _valid6(m.group(1)):
            p.ips.append(m.group(1))
    text_wo6 = IP6_RE.sub(lambda m: "#" * len(m.group(0)) if _valid6(m.group(1)) else m.group(0), text)
    for m in IP_RE.finditer(text_wo6):
        p.ips.append(m.group(1))
        if m.group(2):
            p.port = int(m.group(2))
    pm = PORT_RE.search(text)
    if pm:
        p.port = int(pm.group(1))

    mentions: list[tuple[int, str]] = []
    for m in PHONE_RE.finditer(text):
        n = _norm_phone(m.group(1))
        p.numbers.append(n)
        mentions.append((m.start(), n))
    for s in suspects:
        pats = [rf"\b{re.escape(s['label'].lower())}\b"]
        lab = s["label"].lower()
        mnum = re.fullmatch(r"s(\d+)", lab)
        if mnum:
            pats += [rf"\bs\s?-?{mnum.group(1)}\b", rf"\bsuspect\s*(?:no\.?\s*)?{mnum.group(1)}\b"]
        if s.get("name"):
            parts = [w for w in re.split(r"\s+", s["name"].lower()) if len(w) >= 3]
            pats += [rf"\b{re.escape(s['name'].lower())}\b"] + [rf"\b{re.escape(w)}\b" for w in parts[:1]]
        for pat in pats:
            m = re.search(pat, text)
            if m:
                mentions.append((m.start(), s["number"]))
                break
    mentions.sort()
    for _, n in mentions:
        if n not in p.parties:
            p.parties.append(n)
    if re.search(r"\b(all|every|each|these|the|selected|three|two|both)\b.{0,12}\bsuspects?\b|\bsuspects\b|\btargets\b", text):
        p.all_suspects = True

    m = re.search(r"\btop\s*(\d{1,3})\b|\b(\d{1,3})\s*(?:most|top)\b|\b(?:first|last)\s+(\d{1,3})\b", text)
    if m:
        p.top_n = int(next(g for g in m.groups() if g))
    if re.search(r"\b(duration|longest|long calls|time spent|talk time|minutes)\b", text):
        p.sort_by = "duration"

    extract_window(p, default_year)

    for intent, pat in INTENT_RULES:
        if re.search(pat, text):
            p.intent = intent
            break
    # refinements
    if p.intent in ("ip", "apps") and not p.ips and p.intent == "ip" and re.search(r"\b(app|apps|whatsapp|telegram|vpn|service)\b", text):
        p.intent = "apps"
    if p.ips:
        p.intent = "ip"
    if p.intent == "night" and p.tod:
        p.intent = "window"
    if p.intent in ("between",) and len(p.parties) < 2:
        p.intent = "window" if (p.start or p.end or p.tod) else ("number" if p.numbers else "unknown")
    if p.intent == "window" and not (p.start or p.end or p.tod):
        p.intent = "number" if p.numbers else ("summary" if p.parties else "unknown")
    if p.intent == "unknown":
        if p.start or p.end or p.tod:
            p.intent = "window"
        elif p.numbers:
            p.intent = "number"
        elif p.parties:
            p.intent = "summary"
    return p
