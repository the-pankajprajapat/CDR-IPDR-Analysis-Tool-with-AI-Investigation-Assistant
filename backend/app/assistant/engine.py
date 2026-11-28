"""Evidence-grounded investigation assistant.

Every answer is computed from the case's normalised records by deterministic
analysis functions; the text only restates computed facts and every bullet
references evidence rows (source file + original row number + record id).
If the uploaded data cannot support an answer the assistant says so.

An optional LLM (OpenAI-compatible endpoint, see llm.py) may be used only to
*route* questions the rule-based parser cannot understand. The LLM never
writes findings and never receives the telecom records.
"""
from __future__ import annotations

from collections import Counter

from .. import analysis as A
from .. import db
from . import llm
from .nlp import Parsed, parse

DISCLAIMER = {
    "en": "AI-generated analytical observation. Verify against the referenced source records before treating it as an investigative conclusion.",
    "hi": "यह AI द्वारा तैयार विश्लेषणात्मक अवलोकन है। जाँच निष्कर्ष मानने से पहले संदर्भित मूल रिकॉर्ड से सत्यापन करें।",
}

T = {
    "no_cdr": {"en": "No CDR records have been uploaded to this case yet, so this question cannot be answered.",
               "hi": "इस केस में अभी तक कोई CDR रिकॉर्ड अपलोड नहीं हुआ है, इसलिए इस प्रश्न का उत्तर नहीं दिया जा सकता।"},
    "no_ipdr": {"en": "No IPDR records have been uploaded to this case, so IP / app-usage questions cannot be answered.",
                "hi": "इस केस में कोई IPDR रिकॉर्ड अपलोड नहीं है, इसलिए IP / ऐप उपयोग संबंधी प्रश्न का उत्तर संभव नहीं है।"},
    "not_found": {"en": "Number {n} does not appear in any uploaded record of this case.",
                  "hi": "नंबर {n} इस केस के किसी भी अपलोड किए गए रिकॉर्ड में नहीं मिला।"},
    "no_cdr_for": {"en": "No CDR has been uploaded for {n}; it only appears as a contact in other CDRs.",
                   "hi": "{n} का CDR अपलोड नहीं है; यह केवल अन्य CDR में संपर्क के रूप में दिखता है।"},
    "need_target": {"en": "Please specify which suspect / number you mean. Available CDR targets: {t}.",
                    "hi": "कृपया बताएं कि किस संदिग्ध / नंबर के बारे में पूछ रहे हैं। उपलब्ध CDR: {t}।"},
    "unknown": {"en": "I could not map this question to an analysis that the uploaded data supports. Try one of the suggested questions below.",
                "hi": "यह प्रश्न अपलोड किए गए डेटा पर उपलब्ध किसी विश्लेषण से मेल नहीं खाता। नीचे दिए सुझाए गए प्रश्न आज़माएँ।"},
    "guilt": {"en": "The records can show communication, location and device patterns, but they cannot establish guilt or identify a culprit. That determination must be made by the investigating officer on the basis of verified evidence. I can show the relevant patterns instead:",
              "hi": "रिकॉर्ड संचार, लोकेशन और डिवाइस पैटर्न दिखा सकते हैं, पर अपराध या दोष सिद्ध नहीं कर सकते। यह निर्णय जाँच अधिकारी को सत्यापित साक्ष्यों के आधार पर लेना होगा। मैं संबंधित पैटर्न दिखा सकता हूँ:"},
    "empty_window": {"en": "No records were found for {who} in the requested period ({w}).",
                     "hi": "{who} के लिए अनुरोधित अवधि ({w}) में कोई रिकॉर्ड नहीं मिला।"},
}


def tr(key: str, lang: str, **kw) -> str:
    return T[key][lang].format(**kw)


class Answer:
    def __init__(self, p: Parsed, ctx: A.Ctx):
        self.p, self.ctx, self.lang = p, ctx, p.lang
        self.text = ""
        self.bullets: list[dict] = []
        self.evidence: list[dict] = []
        self._ev_index: dict[tuple, str] = {}
        self.table = None
        self.filters = None
        self.suggestions: list[str] = []
        self.supported = True
        self.extra_evidence_total = 0

    def L(self, en: str, hi: str) -> str:
        return hi if self.lang == "hi" else en

    def ref(self, evs: list[dict], limit: int = 6) -> list[str]:
        refs: list[str] = []
        uniq, seen = [], set()
        for e in evs:
            if (e["kind"], e["id"]) not in seen:
                seen.add((e["kind"], e["id"]))
                uniq.append(e)
        evs = uniq
        for e in evs[:limit]:
            k = (e["kind"], e["id"])
            if k not in self._ev_index:
                if len(self.evidence) >= 80:
                    self.extra_evidence_total += 1
                    continue
                r = f"E{len(self.evidence) + 1}"
                self._ev_index[k] = r
                self.evidence.append({**e, "ref": r})
            refs.append(self._ev_index[k])
        return refs

    def bullet(self, text: str, evs: list[dict] | None = None, limit: int = 6):
        self.bullets.append({"text": text, "refs": self.ref(evs or [], limit)})

    def unsupported(self, msg: str):
        self.supported = False
        self.text = msg

    def to_dict(self) -> dict:
        return {"answer": self.text, "bullets": self.bullets, "evidence": self.evidence, "table": self.table,
                "filters": self.filters, "suggestions": self.suggestions[:5], "supported": self.supported,
                "lang": self.lang, "intent": self.p.intent, "interpreted": self.p.describe(),
                "disclaimer": DISCLAIMER[self.lang], "evidence_truncated": self.extra_evidence_total}


# ---------------------------------------------------------------------------
def answer(case_id: int, question: str, selected: list[str] | None = None) -> dict:
    ctx = A.Ctx(case_id)
    tlist = A.targets(case_id)
    tnums = [t["number"] for t in tlist]
    yr_row = db.query_one("SELECT substr(MIN(ts),1,4) y FROM cdr WHERE case_id=?", (case_id,)) or {}
    yr_row2 = db.query_one("SELECT substr(MIN(start_ts),1,4) y FROM ipdr WHERE case_id=?", (case_id,)) or {}
    default_year = int(yr_row.get("y") or yr_row2.get("y") or 2026)
    suspects = list(ctx.suspects.values())
    p = parse(question, suspects, tnums, default_year)

    if p.intent == "unknown":
        routed = llm.route(question, [{"label": s["label"], "name": s["name"], "number": s["number"]} for s in suspects])
        if routed:
            p.intent = routed.get("intent", "unknown")
            for n in routed.get("parties") or []:
                if n not in p.parties:
                    p.parties.append(n)
            p.start = routed.get("start") or p.start
            p.end = routed.get("end") or p.end
            p.notes.append("routed_by_llm")

    _apply_incident_window(p, case_id)
    a = Answer(p, ctx)
    # parties: explicit mentions, else UI-selected suspects, else (for some intents) all targets
    if not p.parties and selected:
        p.parties = [s for s in selected if s]
    handler = HANDLERS.get(p.intent, h_unknown)
    needs_cdr = p.intent not in ("ip", "apps", "help", "guilt", "unknown")
    if needs_cdr and not tnums:
        a.unsupported(tr("no_cdr", a.lang))
        a.suggestions = _default_suggestions(ctx, tnums, a.lang)
        return a.to_dict()
    handler(a, case_id, tnums)
    if not a.suggestions:
        a.suggestions = _default_suggestions(ctx, tnums, a.lang)
    return a.to_dict()


def _apply_incident_window(p: Parsed, case_id: int):
    """'after the incident' / 'during the incident' use the case's recorded incident window."""
    if p.start or p.end or not any(w in p.text for w in ("incident", "crime", "robbery", "वारदात", "घटना")):
        return
    case = db.query_one("SELECT incident_start, incident_end FROM cases WHERE id=?", (case_id,))
    if not case or not case["incident_start"]:
        p.notes.append("no_incident_window")
        return
    s, e = case["incident_start"], case["incident_end"] or case["incident_start"]
    if any(w in p.text for w in ("after", "since", "following", "बाद")):
        p.start = e
    elif any(w in p.text for w in ("before", "prior", "पहले")):
        p.end = s
    else:
        from datetime import timedelta
        p.start = (A.parse(s) - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
        p.end = (A.parse(e) + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    p.notes.append("incident_window")


def _who(a: Answer, n: str) -> str:
    return a.ctx.short(n)


def _window_str(p: Parsed) -> str:
    if p.start and p.end:
        return f"{p.start} → {p.end}"
    if p.start:
        return f"after {p.start}"
    if p.end:
        return f"before {p.end}"
    if p.tod:
        return f"daily {p.tod[0]}–{p.tod[1]}"
    return "entire record period"


def _check_party(a: Answer, case_id: int, n: str, tnums: list[str], need_cdr: bool = True) -> bool:
    if n in tnums:
        return True
    seen = db.query_one("SELECT COUNT(*) c FROM cdr WHERE case_id=? AND other=?", (case_id, n))["c"]
    seen_ip = db.query_one("SELECT COUNT(*) c FROM ipdr WHERE case_id=? AND msisdn=?", (case_id, n))["c"]
    if not seen and not seen_ip:
        a.unsupported(tr("not_found", a.lang, n=_who(a, n)))
        return False
    if need_cdr:
        a.unsupported(tr("no_cdr_for", a.lang, n=_who(a, n)))
        a.suggestions = [a.L(f"Who contacted {n}?", f"{n} से किसने बात की?")]
        return False
    return True


def _targets_for(a: Answer, tnums: list[str], require_one=False) -> list[str] | None:
    ts = [n for n in a.p.parties if n in tnums]
    if ts:
        return ts
    if a.p.parties:  # mentioned numbers without CDR
        return []
    if require_one and len(tnums) > 1:
        return None
    return tnums


def _tfilter(a: Answer, **kw):
    f = {"kind": "cdr"}
    if a.p.start:
        f["start"] = a.p.start
    if a.p.end:
        f["end"] = a.p.end
    if a.p.tod:
        f["tod"] = list(a.p.tod)
    f.update({k: v for k, v in kw.items() if v})
    return f


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------
def h_help(a: Answer, case_id, tnums):
    a.text = a.L(
        "I answer questions about the records uploaded to this case and link every finding to the source file and row. Examples:",
        "मैं इस केस में अपलोड किए गए रिकॉर्ड पर प्रश्नों के उत्तर देता हूँ और हर निष्कर्ष को मूल फ़ाइल व पंक्ति से जोड़ता हूँ। उदाहरण:")
    a.suggestions = _default_suggestions(a.ctx, tnums, a.lang, n=5)


def h_guilt(a: Answer, case_id, tnums):
    a.text = tr("guilt", a.lang)
    a.suggestions = _default_suggestions(a.ctx, tnums, a.lang)


def h_unknown(a: Answer, case_id, tnums):
    a.unsupported(tr("unknown", a.lang))
    a.suggestions = _default_suggestions(a.ctx, tnums, a.lang, n=5)


def h_top(a: Answer, case_id, tnums):
    ts = _targets_for(a, tnums)
    if ts == []:
        _check_party(a, case_id, a.p.parties[0], tnums)
        return
    n = a.p.top_n or 5
    by = a.p.sort_by
    rows_out = []
    lines = []
    for t in ts:
        items = [c for c in A.top_contacts(case_id, t, limit=0, start=a.p.start, end=a.p.end, by=by, tod=a.p.tod)
                 if c["standard"]][:n]
        if not items:
            continue
        lines.append(t)
        for i, c in enumerate(items, 1):
            evs = A.fetch_cdr(case_id, ids=[c["first_id"], c["last_id"]])
            txt = a.L(
                f"{_who(a, t)} → {c['other_label']}: {c['total']} records ({c['calls']} calls, {c['sms']} SMS), "
                f"talk time {A.fmt_dur(c['duration'])}, in/out {c['incoming']}/{c['outgoing']}, night {c['night']}; "
                f"first {c['first_ts']}, last {c['last_ts']}"
                + (f"; also in {c['common_with']} target CDRs" if c["common_with"] > 1 else ""),
                f"{_who(a, t)} → {c['other_label']}: {c['total']} रिकॉर्ड ({c['calls']} कॉल, {c['sms']} SMS), "
                f"बातचीत {A.fmt_dur(c['duration'])}, आने/जाने वाली {c['incoming']}/{c['outgoing']}, रात {c['night']}; "
                f"पहला {c['first_ts']}, आखिरी {c['last_ts']}"
                + (f"; {c['common_with']} CDR में साझा" if c["common_with"] > 1 else ""))
            a.bullet(f"{i}. " + txt, [a.ctx.ev(r) for r in evs])
            rows_out.append([_who(a, t), c["other_label"], c["total"], c["calls"], c["sms"], A.fmt_dur(c["duration"]),
                             f"{c['incoming']}/{c['outgoing']}", c["night"], c["first_ts"], c["last_ts"]])
    if not rows_out:
        a.unsupported(tr("empty_window", a.lang, who=", ".join(_who(a, t) for t in ts), w=_window_str(a.p)))
        return
    crit = a.L("talk time" if by == "duration" else "number of communications",
               "बातचीत की अवधि" if by == "duration" else "संचार की संख्या")
    a.text = a.L(f"Top {n} contacts by {crit} ({_window_str(a.p)}). SMS sender IDs and short codes are excluded.",
                 f"{crit} के आधार पर शीर्ष {n} संपर्क ({_window_str(a.p)})। SMS सेंडर ID और शॉर्ट कोड शामिल नहीं हैं।")
    a.table = {"columns": ["Target", "Contact", "Total", "Calls", "SMS", "Talk time", "In/Out", "Night", "First", "Last"],
               "rows": rows_out}
    a.filters = _tfilter(a, target=ts[0] if len(ts) == 1 else None)
    first_other = rows_out[0][1].split(" (")[-1].rstrip(")") if rows_out else ""
    a.suggestions = [a.L(f"Show calls between {ts[0]} and {first_other}", f"{ts[0]} और {first_other} के बीच कॉल दिखाओ"),
                     a.L("Which numbers are common between the suspects?", "संदिग्धों के बीच कॉमन नंबर कौन से हैं?"),
                     a.L(f"Show unusual patterns for {ts[0]}", f"{ts[0]} के असामान्य पैटर्न दिखाओ")]


def h_common(a: Answer, case_id, tnums):
    sel = [n for n in a.p.parties if n in tnums]
    missing = [n for n in a.p.parties if n not in tnums]
    if len(sel) < 2:
        sel = tnums if not a.p.parties or a.p.all_suspects else sel
    if len(sel) < 2:
        msg = a.L(f"At least two CDR datasets are needed for common-number analysis. CDRs available for: {', '.join(_who(a, t) for t in tnums)}.",
                  f"कॉमन नंबर विश्लेषण के लिए कम से कम दो CDR चाहिए। उपलब्ध CDR: {', '.join(_who(a, t) for t in tnums)}।")
        if missing:
            msg += " " + a.L(f"No CDR uploaded for: {', '.join(missing)}.", f"इनका CDR अपलोड नहीं है: {', '.join(missing)}।")
        a.unsupported(msg)
        return
    res = A.common_numbers(case_id, sel)
    names = ", ".join(_who(a, t) for t in sel)
    if not res["common"] and not res["links"]:
        a.text = a.L(f"No common numbers or direct links were found between {names} in the uploaded CDRs.",
                     f"अपलोड किए गए CDR में {names} के बीच कोई कॉमन नंबर या सीधा संपर्क नहीं मिला।")
        return
    a.text = a.L(f"Across the CDRs of {names}: {len(res['common'])} common number(s) and {len(res['links'])} direct suspect-to-suspect link(s).",
                 f"{names} के CDR में: {len(res['common'])} कॉमन नंबर और {len(res['links'])} सीधे संदिग्ध-से-संदिग्ध संपर्क।")
    if missing:
        a.text += " " + a.L(f"(No CDR uploaded for {', '.join(missing)} - excluded.)", f"({', '.join(missing)} का CDR अपलोड नहीं - शामिल नहीं।)")
    rows = []
    for c in res["common"][:15]:
        per = "; ".join(f"{pt['target_label']}: {pt['count']}× ({pt['first'][:16]} → {pt['last'][:16]})" for pt in c["per_target"])
        a.bullet(a.L(f"{c['label']} is common to {c['targets']} targets — {per}",
                     f"{c['label']} {c['targets']} संदिग्धों में कॉमन — {per}"), c["evidence"], limit=4)
        rows.append([c["label"], c["targets"], c["total"], per])
    for l in res["links"][:6]:
        a.bullet(a.L(f"Direct link {l['a_label']} ↔ {l['b_label']}: {l['communications']} communications ({l['night']} at night), {l['first']} → {l['last']}",
                     f"सीधा संपर्क {l['a_label']} ↔ {l['b_label']}: {l['communications']} बार ({l['night']} रात में), {l['first']} → {l['last']}"),
                 l["evidence"], limit=4)
    a.table = {"columns": ["Common number", "Targets", "Records", "Per target"], "rows": rows}
    a.filters = {"kind": "cdr", "other": res["common"][0]["number"]} if res["common"] else None
    if res["common"]:
        top = res["common"][0]["number"]
        a.suggestions = [a.L(f"Who contacted {top}?", f"{top} से किसने बात की?"),
                         a.L("Explain the network graph", "नेटवर्क ग्राफ समझाओ"),
                         a.L("When were the suspects at the same location?", "संदिग्ध एक साथ कहाँ थे?")]


def _calls_list(a: Answer, recs: list[dict], header: str, limit: int = 40):
    rows = []
    for r in recs[:limit]:
        rows.append([r["ts"], _who(a, r["target"]), r["direction"] or "?", a.ctx.short(r["other"]), r["service"],
                     A.fmt_dur(r["duration"]) if r["service"] == "VOICE" else "-", r["address"] or r["cell_first"] or "-",
                     f"{a.ctx.files.get(r['file_id'])} #{r['row_no']}"])
    a.table = {"columns": ["Timestamp", "Target", "Dir", "Other party", "Type", "Duration", "Location", "Source"], "rows": rows}
    a.ref([a.ctx.ev(r) for r in recs[:limit]], limit=limit)
    if len(recs) > limit:
        a.bullet(a.L(f"Showing first {limit} of {len(recs)} records - open the Records view to see all.",
                     f"{len(recs)} में से पहले {limit} रिकॉर्ड दिखाए गए - सभी के लिए Records देखें।"))


def h_between(a: Answer, case_id, tnums):
    x, y = a.p.parties[0], a.p.parties[1]
    if x not in tnums and y not in tnums:
        for n in (x, y):
            if not _check_party(a, case_id, n, tnums, need_cdr=False):
                return
        a.unsupported(a.L(f"Neither {x} nor {y} has an uploaded CDR, so direct communication between them cannot be checked.",
                          f"{x} और {y} दोनों में से किसी का CDR अपलोड नहीं है, इसलिए इनके बीच संपर्क जाँचा नहीं जा सकता।"))
        return
    tod = a.p.tod
    if a.p.intent == "night" or "night" in a.p.text and not tod and not a.p.start:
        tod = ("22:00", "05:59")
    recs = []
    for t, o in ((x, y), (y, x)):
        if t in tnums:
            recs += A.fetch_cdr(case_id, target=t, other=o, start=a.p.start, end=a.p.end, tod=tod)
    recs.sort(key=lambda r: r["ts"])
    if not recs:
        a.text = a.L(f"No communication between {_who(a, x)} and {_who(a, y)} was found in the uploaded CDRs ({_window_str(a.p)}).",
                     f"अपलोड किए गए CDR में {_who(a, x)} और {_who(a, y)} के बीच कोई संपर्क नहीं मिला ({_window_str(a.p)})।")
        return
    voice = [r for r in recs if r["service"] == "VOICE"]
    night = sum(A.is_night(r["ts"]) for r in recs)
    both = x in tnums and y in tnums
    a.text = a.L(
        f"{len(recs)} records of communication between {_who(a, x)} and {_who(a, y)} ({_window_str(a.p)}): "
        f"{len(voice)} calls, talk time {A.fmt_dur(sum(r['duration'] or 0 for r in voice))}, {night} at night. "
        f"First {recs[0]['ts']}, last {recs[-1]['ts']}."
        + (" Both CDRs are uploaded, so the same call may appear twice (once in each CDR)." if both else ""),
        f"{_who(a, x)} और {_who(a, y)} के बीच {len(recs)} संचार रिकॉर्ड ({_window_str(a.p)}): "
        f"{len(voice)} कॉल, कुल बातचीत {A.fmt_dur(sum(r['duration'] or 0 for r in voice))}, {night} रात में। "
        f"पहला {recs[0]['ts']}, आखिरी {recs[-1]['ts']}।"
        + (" दोनों के CDR अपलोड हैं, इसलिए एक ही कॉल दोनों CDR में दिख सकती है।" if both else ""))
    a.bullet(a.L(f"First communication: {recs[0]['ts']}", f"पहला संपर्क: {recs[0]['ts']}"), [a.ctx.ev(recs[0])])
    a.bullet(a.L(f"Last communication: {recs[-1]['ts']}", f"आखिरी संपर्क: {recs[-1]['ts']}"), [a.ctx.ev(recs[-1])])
    days = Counter(r["ts"][:10] for r in recs)
    d, c = days.most_common(1)[0]
    a.bullet(a.L(f"Busiest day: {d} with {c} records", f"सबसे सक्रिय दिन: {d} ({c} रिकॉर्ड)"),
             [a.ctx.ev(r) for r in recs if r["ts"].startswith(d)])
    _calls_list(a, recs, "")
    t = x if x in tnums else y
    a.filters = _tfilter(a, target=t, other=y if t == x else x)
    a.suggestions = [a.L(f"When were {x} and {y} at the same location?", f"{x} और {y} एक साथ कहाँ थे?"),
                     a.L(f"Common numbers between {x} and {y}", f"{x} और {y} के बीच कॉमन नंबर")]


def h_window(a: Answer, case_id, tnums):
    if len(a.p.parties) >= 2:
        return h_between(a, case_id, tnums)
    ts = _targets_for(a, tnums)
    other = None
    if ts == []:
        other = a.p.parties[0]
        if not _check_party(a, case_id, other, tnums, need_cdr=False):
            return
        ts = tnums
    recs = []
    for t in ts:
        recs += A.fetch_cdr(case_id, target=t, other=other, start=a.p.start, end=a.p.end, tod=a.p.tod)
    recs.sort(key=lambda r: r["ts"])
    who = ", ".join(_who(a, t) for t in ts) if not other else _who(a, other)
    if not recs:
        a.text = tr("empty_window", a.lang, who=who, w=_window_str(a.p))
        return
    cnt = Counter(r["other"] for r in recs if r["other_valid"])
    a.text = a.L(f"{len(recs)} records for {who} in {_window_str(a.p)} involving {len(cnt)} distinct numbers.",
                 f"{who} के {len(recs)} रिकॉर्ड ({_window_str(a.p)}), {len(cnt)} अलग-अलग नंबरों के साथ।")
    for o, c in cnt.most_common(5):
        rs = [r for r in recs if r["other"] == o]
        a.bullet(a.L(f"{a.ctx.short(o)}: {c} records ({rs[0]['ts']} → {rs[-1]['ts']})",
                     f"{a.ctx.short(o)}: {c} रिकॉर्ड ({rs[0]['ts']} → {rs[-1]['ts']})"), [a.ctx.ev(r) for r in rs])
    _calls_list(a, recs, "")
    a.filters = _tfilter(a, target=ts[0] if len(ts) == 1 else None, other=other)
    a.suggestions = [a.L(f"Where was {ts[0]} during this time?", f"इस समय {ts[0]} कहाँ था?")]


def h_number(a: Answer, case_id, tnums):
    n = a.p.numbers[0] if a.p.numbers else a.p.parties[0]
    if n in tnums:
        return h_summary(a, case_id, tnums)
    if not _check_party(a, case_id, n, tnums, need_cdr=False):
        return
    rows = db.query("SELECT target, COUNT(*) c, MIN(ts) f, MAX(ts) l, SUM(COALESCE(duration,0)) d, MIN(id) fi, MAX(id) li "
                    "FROM cdr WHERE case_id=? AND other=? GROUP BY target ORDER BY c DESC", (case_id, n))
    if not rows:
        ip = A.fetch_ipdr(case_id, msisdn=n)
        a.text = a.L(f"{n} appears only in IPDR ({len(ip)} sessions) and not in any CDR.",
                     f"{n} केवल IPDR में है ({len(ip)} सेशन), किसी CDR में नहीं।")
        a.ref([a.ctx.ev(r, "ipdr") for r in ip[:10]], 10)
        return
    a.text = a.L(f"{_who(a, n)} appears in {len(rows)} target CDR(s).", f"{_who(a, n)} {len(rows)} CDR में मौजूद है।")
    for r in rows:
        recs = A.fetch_cdr(case_id, target=r["target"], other=n)
        a.bullet(a.L(f"{_who(a, r['target'])}: {r['c']} records, talk time {A.fmt_dur(r['d'])}, first {r['f']}, last {r['l']}",
                     f"{_who(a, r['target'])}: {r['c']} रिकॉर्ड, बातचीत {A.fmt_dur(r['d'])}, पहला {r['f']}, आखिरी {r['l']}"),
                 [a.ctx.ev(recs[0]), a.ctx.ev(recs[-1])] + [a.ctx.ev(x) for x in recs[1:4]])
    a.filters = {"kind": "cdr", "other": n}
    a.suggestions = [a.L(f"Show calls between {rows[0]['target']} and {n}", f"{rows[0]['target']} और {n} के बीच कॉल दिखाओ")]


def h_first_last(a: Answer, case_id, tnums):
    if len(a.p.parties) >= 2:
        return h_between(a, case_id, tnums)
    if a.p.parties and a.p.parties[0] not in tnums:
        return h_number(a, case_id, tnums)
    ts = _targets_for(a, tnums)
    a.text = a.L("First and last records per target:", "प्रत्येक संदिग्ध का पहला और आखिरी रिकॉर्ड:")
    for t in ts:
        recs = A.fetch_cdr(case_id, target=t, start=a.p.start, end=a.p.end)
        if recs:
            a.bullet(a.L(f"{_who(a, t)}: first {recs[0]['ts']} with {a.ctx.short(recs[0]['other'])}; last {recs[-1]['ts']} with {a.ctx.short(recs[-1]['other'])}",
                         f"{_who(a, t)}: पहला {recs[0]['ts']} ({a.ctx.short(recs[0]['other'])}); आखिरी {recs[-1]['ts']} ({a.ctx.short(recs[-1]['other'])})"),
                     [a.ctx.ev(recs[0]), a.ctx.ev(recs[-1])])


def h_summary(a: Answer, case_id, tnums):
    ts = [n for n in a.p.parties if n in tnums]
    if a.p.parties and not ts:
        return h_number(a, case_id, tnums)
    if not ts:  # case-wise summary
        ov = A.overview(case_id)
        c = ov["counts"]
        a.text = a.L(f"Case summary: {len(ov['files'])} files imported ({c['cdr']} CDR records, {c['ipdr']} IPDR sessions, "
                     f"{c['towers']} cell sites). {len(ov['targets'])} target CDR(s). {len(ov['highlights'])} automatically detected pattern(s):",
                     f"केस सारांश: {len(ov['files'])} फ़ाइलें ({c['cdr']} CDR रिकॉर्ड, {c['ipdr']} IPDR सेशन, {c['towers']} सेल साइट)। "
                     f"{len(ov['targets'])} CDR लक्ष्य। {len(ov['highlights'])} स्वतः पहचाने गए पैटर्न:")
        for s in ov["targets"]:
            a.bullet(a.L(f"{s['display']}: {s['records']} records, {s['unique_contacts']} contacts, in/out {s['incoming']}/{s['outgoing']}, "
                         f"night {s['night_pct']}%, {s['first_ts']} → {s['last_ts']}",
                         f"{s['display']}: {s['records']} रिकॉर्ड, {s['unique_contacts']} संपर्क, आने/जाने वाली {s['incoming']}/{s['outgoing']}, "
                         f"रात {s['night_pct']}%, {s['first_ts']} → {s['last_ts']}"),
                     [a.ctx.ev(r) for r in A.fetch_cdr(case_id, ids=[s["first_id"], s["last_id"]])])
        for h in ov["highlights"][:10]:
            a.bullet(f"⚑ {h['title']} — {h['detail']}", h["evidence"], limit=3)
        a.suggestions = [h["question"] for h in ov["highlights"][:4]]
        return
    for t in ts:
        s = A.target_summary(case_id, t, a.p.start, a.p.end)
        if not s["records"]:
            a.bullet(tr("empty_window", a.lang, who=_who(a, t), w=_window_str(a.p)))
            continue
        a.text = a.L(f"Profile of {a.ctx.label(t)} ({_window_str(a.p)}).", f"{a.ctx.label(t)} का प्रोफ़ाइल ({_window_str(a.p)})।")
        ev = [a.ctx.ev(r) for r in A.fetch_cdr(case_id, ids=[s["first_id"], s["last_id"]])]
        a.bullet(a.L(f"{s['records']} records over {s['days_active']} active days ({s['first_ts']} → {s['last_ts']}); {s['voice_calls']} calls, {s['sms']} SMS",
                     f"{s['days_active']} सक्रिय दिनों में {s['records']} रिकॉर्ड ({s['first_ts']} → {s['last_ts']}); {s['voice_calls']} कॉल, {s['sms']} SMS"), ev)
        a.bullet(a.L(f"Incoming/outgoing: {s['incoming']}/{s['outgoing']} (ratio {s['in_out_ratio']}); total talk time {A.fmt_dur(s['total_duration'])}",
                     f"आने/जाने वाली: {s['incoming']}/{s['outgoing']} (अनुपात {s['in_out_ratio']}); कुल बातचीत {A.fmt_dur(s['total_duration'])}"))
        a.bullet(a.L(f"{s['unique_contacts']} unique contacts; {s['night_records']} night-time records ({s['night_pct']}%)",
                     f"{s['unique_contacts']} अलग संपर्क; {s['night_records']} रात के रिकॉर्ड ({s['night_pct']}%)"))
        a.bullet(a.L(f"Handsets (IMEI): {', '.join(s['imeis']) or 'not in data'}; SIMs (IMSI): {', '.join(s['imsis']) or 'not in data'}; {s['cells']} distinct cells",
                     f"हैंडसेट (IMEI): {', '.join(s['imeis']) or 'डेटा में नहीं'}; सिम (IMSI): {', '.join(s['imsis']) or 'डेटा में नहीं'}; {s['cells']} अलग सेल"))
        top = [c for c in A.top_contacts(case_id, t, limit=0, start=a.p.start, end=a.p.end) if c["standard"]][:3]
        for c in top:
            a.bullet(a.L(f"Frequent contact {c['other_label']}: {c['total']} records", f"प्रमुख संपर्क {c['other_label']}: {c['total']} रिकॉर्ड"),
                     [a.ctx.ev(r) for r in A.fetch_cdr(case_id, ids=[c["first_id"], c["last_id"]])])
        pats = A.unusual_patterns(case_id, t)[:3]
        for u in pats:
            a.bullet(f"⚑ {u['title']} — {u['detail']}", u["evidence"], limit=3)
        a.filters = _tfilter(a, target=t)
        a.suggestions = [a.L(f"Top 5 contacts of {t}", f"{t} के शीर्ष 5 संपर्क"), a.L(f"Tower timeline of {t}", f"{t} की टावर लोकेशन"),
                         a.L(f"IMEI and SIM changes of {t}", f"{t} का IMEI / सिम बदलाव")]


def h_night(a: Answer, case_id, tnums):
    if len(a.p.parties) >= 2:
        return h_between(a, case_id, tnums)
    ts = _targets_for(a, tnums)
    if ts == []:
        _check_party(a, case_id, a.p.parties[0], tnums)
        return
    tod = ("22:00", "05:59")
    a.text = a.L(f"Night-time activity (22:00–06:00), {_window_str(a.p)}:", f"रात की गतिविधि (22:00–06:00), {_window_str(a.p)}:")
    all_recs = []
    for t in ts:
        recs = A.fetch_cdr(case_id, target=t, start=a.p.start, end=a.p.end, tod=tod)
        total = len(A.fetch_cdr(case_id, target=t, start=a.p.start, end=a.p.end))
        if not recs:
            a.bullet(a.L(f"{_who(a, t)}: no night-time records", f"{_who(a, t)}: रात में कोई रिकॉर्ड नहीं"))
            continue
        cnt = Counter(r["other"] for r in recs)
        top = ", ".join(f"{a.ctx.short(o)} ({c})" for o, c in cnt.most_common(3))
        a.bullet(a.L(f"{_who(a, t)}: {len(recs)} of {total} records at night ({100 * len(recs) / max(total, 1):.0f}%); main night contacts: {top}",
                     f"{_who(a, t)}: {total} में से {len(recs)} रिकॉर्ड रात में ({100 * len(recs) / max(total, 1):.0f}%); रात के मुख्य संपर्क: {top}"),
                 [a.ctx.ev(r) for r in recs], limit=5)
        all_recs += recs
    all_recs.sort(key=lambda r: r["ts"])
    if all_recs:
        _calls_list(a, all_recs, "", limit=30)
    a.filters = {"kind": "cdr", "night": True, **({"target": ts[0]} if len(ts) == 1 else {})}


def h_location(a: Answer, case_id, tnums):
    ts = _targets_for(a, tnums)
    if ts == []:
        _check_party(a, case_id, a.p.parties[0], tnums)
        return
    repeated = any(w in a.p.text for w in ("repeat", "most", "frequent", "top", "often", "visited", "regular", "common"))
    if not (a.p.start or a.p.end) and not repeated and len(ts) > 1:
        repeated = True  # without a window, a per-target top-tower view is more useful
    out_rows = []
    any_loc = False
    for t in ts:
        loc = A.location_timeline(case_id, t, a.p.start, a.p.end)
        if loc["with_cell"] == 0:
            a.bullet(a.L(f"{_who(a, t)}: the CDR contains no cell IDs for this period - location cannot be determined.",
                         f"{_who(a, t)}: इस अवधि के CDR में सेल ID नहीं है - लोकेशन निर्धारित नहीं हो सकती।"))
            continue
        any_loc = True
        if loc["unknown_cells"]:
            a.bullet(a.L(f"{_who(a, t)}: {len(loc['unknown_cells'])} cell ID(s) have no coordinates in the tower list ({', '.join(loc['unknown_cells'][:3])}).",
                         f"{_who(a, t)}: {len(loc['unknown_cells'])} सेल ID के निर्देशांक टावर सूची में नहीं हैं ({', '.join(loc['unknown_cells'][:3])})।"))
        if repeated:
            for tw in loc["towers"][:a.p.top_n or 5]:
                a.bullet(a.L(f"{_who(a, t)} — {tw['address'] or tw['cell']} [{tw['cell']}]: {tw['count']} records on {tw['days']} day(s), {tw['night']} at night ({tw['first'][:16]} → {tw['last'][:16]})",
                             f"{_who(a, t)} — {tw['address'] or tw['cell']} [{tw['cell']}]: {tw['days']} दिनों में {tw['count']} रिकॉर्ड, {tw['night']} रात में"),
                         [a.ctx.ev(r) for r in A.fetch_cdr(case_id, ids=tw["ids"][:4])])
                out_rows.append([_who(a, t), tw["address"] or "-", tw["cell"], tw["count"], tw["days"], tw["night"], tw["first"], tw["last"]])
        else:
            for s in loc["stays"][:40]:
                out_rows.append([_who(a, t), s["start"], s["end"], s["address"] or "-", s["cell"], s["count"], f"{s['file']} #{s['row']}"])
            for s in loc["stays"][:20]:
                end_s = s["end"][11:16] if s["end"][:10] == s["start"][:10] else s["end"][5:16]
                a.bullet(f"{s['start'][5:16]} → {end_s}  {s['address'] or s['cell']} ({s['count']})",
                         [a.ctx.ev(r) for r in A.fetch_cdr(case_id, ids=s["ids"][:2])], limit=2)
    if not any_loc:
        a.supported = False
        a.text = a.L("Location cannot be determined from the uploaded data for the requested target(s).",
                     "अपलोड किए गए डेटा से अनुरोधित लक्ष्य की लोकेशन निर्धारित नहीं की जा सकती।")
        return
    if repeated:
        a.text = a.L(f"Most used cell towers ({_window_str(a.p)}):", f"सबसे अधिक उपयोग किए गए टावर ({_window_str(a.p)}):")
        a.table = {"columns": ["Target", "Address", "Cell ID", "Records", "Days", "Night", "First", "Last"], "rows": out_rows}
    else:
        a.text = a.L(f"Tower-location sequence of {', '.join(_who(a, t) for t in ts)} ({_window_str(a.p)}). Consecutive records on the same cell are merged.",
                     f"{', '.join(_who(a, t) for t in ts)} का टावर लोकेशन क्रम ({_window_str(a.p)})। एक ही सेल के लगातार रिकॉर्ड जोड़े गए हैं।")
        a.table = {"columns": ["Target", "From", "To", "Address", "Cell ID", "Records", "Source"], "rows": out_rows}
    a.filters = {"kind": "location", "target": ts[0], "start": a.p.start, "end": a.p.end}
    a.suggestions = [a.L("When were the suspects at the same location?", "संदिग्ध एक साथ कहाँ थे?"),
                     a.L(f"Where was {ts[0]} on the night of 14 March?", f"14 मार्च की रात {ts[0]} कहाँ था?")]


def h_colocation(a: Answer, case_id, tnums):
    sel = [n for n in a.p.parties if n in tnums]
    if len(sel) < 2:
        sel = tnums
    if len(sel) < 2:
        a.unsupported(a.L("Co-location analysis needs CDRs of at least two targets.", "सह-लोकेशन विश्लेषण के लिए कम से कम दो CDR चाहिए।"))
        return
    eps = A.colocation(case_id, sel, start=a.p.start, end=a.p.end)
    if not eps:
        a.text = a.L(f"No instances found where {', '.join(_who(a, t) for t in sel)} were within 1 km of each other within 30 minutes ({_window_str(a.p)}).",
                     f"{', '.join(_who(a, t) for t in sel)} के 30 मिनट के भीतर 1 किमी के दायरे में होने का कोई उदाहरण नहीं मिला।")
        return
    a.text = a.L(f"{len(eps)} co-location episode(s): records of two targets within 1 km and 30 minutes of each other ({_window_str(a.p)}). Tower proximity indicates the same area, not a confirmed meeting.",
                 f"{len(eps)} सह-लोकेशन घटनाएँ: दो संदिग्धों के रिकॉर्ड 30 मिनट और 1 किमी के भीतर। टावर निकटता एक ही क्षेत्र दर्शाती है, पुष्ट मुलाकात नहीं।")
    rows = []
    for e in eps[:15]:
        a.bullet(f"{e['a_label']} & {e['b_label']}: {e['start']} → {e['end'][11:]} — {e['place']} (≤{e['min_km']} km, {e['matches']} matches)",
                 e["evidence"], limit=4)
        rows.append([e["a_label"], e["b_label"], e["start"], e["end"], e["place"], e["min_km"], e["matches"]])
    a.table = {"columns": ["Target A", "Target B", "From", "To", "Area", "Min km", "Matches"], "rows": rows}
    a.filters = {"kind": "cdr", "ids": [e["id"] for e in a.evidence][:200]}


def h_devices(a: Answer, case_id, tnums):
    ts = _targets_for(a, tnums)
    if ts == []:
        _check_party(a, case_id, a.p.parties[0], tnums)
        return
    dev = A.devices(case_id)
    pts = [x for x in dev["per_target"] if x["target"] in ts]
    unavailable = [x for x in pts if not x["available"]]
    for x in unavailable:
        a.bullet(a.L(f"{x['target_label']}: the CDR does not contain {x['type']} values - {x['type']} changes cannot be checked.",
                     f"{x['target_label']}: CDR में {x['type']} उपलब्ध नहीं है - {x['type']} बदलाव जाँचे नहीं जा सकते।"))
    changes = [c for c in dev["changes"] if c["target"] in ts and (not a.p.start or c["ts"] >= a.p.start) and (not a.p.end or c["ts"] <= a.p.end)]
    for c in changes:
        flap = a.L(" (switches back and forth - may be a dual-SIM handset reporting two IMEIs)", " (बार-बार बदलाव - डुअल-सिम हैंडसेट हो सकता है)") if c["switches_between_pair"] > 2 else ""
        a.bullet(a.L(f"{c['target_label']}: {c['type']} changed from {c['from']} to {c['to']} — last seen old value {c['last_old_ts']}, new value first seen {c['ts']}{flap}",
                     f"{c['target_label']}: {c['type']} {c['from']} से {c['to']} में बदला — पुराना आखिरी बार {c['last_old_ts']}, नया पहली बार {c['ts']}{flap}"),
                 c["evidence"])
    shared = [s for s in dev["shared_imei"] if any(n["number"] in ts for n in s["numbers"])]
    for s in shared:
        a.bullet(a.L(f"Handset IMEI {s['imei']} was used with multiple numbers: " + "; ".join(f"{n['label']} {n['first'][:16]} → {n['last'][:16]} ({n['source']})" for n in s["numbers"]),
                     f"हैंडसेट IMEI {s['imei']} कई नंबरों के साथ उपयोग हुआ: " + "; ".join(f"{n['label']} {n['first'][:16]} → {n['last'][:16]} ({n['source']})" for n in s["numbers"])),
                 s["evidence"])
    rows = []
    for x in pts:
        for v in x["values"]:
            rows.append([x["target_label"], x["type"], v["value"], v["count"], v["first"], v["last"]])
    a.table = {"columns": ["Target", "Type", "Value", "Records", "First seen", "Last seen"], "rows": rows}
    if not changes and not shared:
        a.text = a.L(f"No IMEI/IMSI changes detected for {', '.join(_who(a, t) for t in ts)} in the uploaded CDRs.",
                     f"अपलोड किए गए CDR में {', '.join(_who(a, t) for t in ts)} के लिए कोई IMEI/IMSI बदलाव नहीं मिला।")
        if len(unavailable) == len(pts):
            a.supported = False
    else:
        a.text = a.L(f"{len(changes)} IMEI/SIM change event(s) and {len(shared)} handset(s) shared between numbers:",
                     f"{len(changes)} IMEI/सिम बदलाव और {len(shared)} हैंडसेट कई नंबरों में साझा:")
    a.filters = {"kind": "devices"}


def h_gaps(a: Answer, case_id, tnums):
    ts = _targets_for(a, tnums)
    if ts == []:
        _check_party(a, case_id, a.p.parties[0], tnums)
        return
    a.text = a.L("Longest inactivity gaps (possible switch-off / phone not in use):", "सबसे लंबे निष्क्रिय अंतराल (संभावित फोन बंद):")
    found = False
    for t in ts:
        recs = A.fetch_cdr(case_id, target=t, start=a.p.start, end=a.p.end)
        for gp in A.inactivity_gaps(recs, 3)[:4]:
            g, x, b = gp["hours"], gp["before"], gp["after"]
            found = True
            kind = a.L("typical overnight rest" if gp["overnight"] else ("unusual - begins after late-night activity" if gp["after_night_activity"] else "unusual for this subscriber"),
                       "सामान्य रात्रि विश्राम" if gp["overnight"] else ("असामान्य - देर रात की गतिविधि के बाद" if gp["after_night_activity"] else "असामान्य"))
            a.bullet(a.L(f"{_who(a, t)}: {g:.1f} h with no records ({kind}) — {x['ts']} → {b['ts']} (last cell {x['address'] or x['cell_first']}, next cell {b['address'] or b['cell_first']})",
                         f"{_who(a, t)}: {g:.1f} घंटे कोई रिकॉर्ड नहीं ({kind}) — {x['ts']} → {b['ts']} (आखिरी सेल {x['address'] or x['cell_first']})"), [a.ctx.ev(x), a.ctx.ev(b)])
    if not found:
        a.text = a.L("No inactivity gaps longer than 3 hours were found.", "3 घंटे से लंबा कोई निष्क्रिय अंतराल नहीं मिला।")
    a.bullets.append({"text": a.L("Note: a gap only means no CDR events; it does not prove the phone was switched off.",
                                  "नोट: अंतराल का अर्थ केवल CDR रिकॉर्ड न होना है; यह फोन बंद होने का प्रमाण नहीं है।"), "refs": []})


def h_unusual(a: Answer, case_id, tnums):
    ts = _targets_for(a, tnums)
    if ts == []:
        _check_party(a, case_id, a.p.parties[0], tnums)
        return
    total = 0
    for t in ts:
        for u in A.unusual_patterns(case_id, t)[:8]:
            total += 1
            a.bullet(f"[{u['severity'].upper()}] {_who(a, t)} — {u['title']}: {u['detail']}", u["evidence"], limit=4)
    a.text = a.L(f"{total} unusual pattern(s) detected by rule-based checks (night-only contacts, very short calls, new frequent contacts, activity spikes, inactivity gaps, one-off long calls):",
                 f"नियम-आधारित जाँच से {total} असामान्य पैटर्न मिले (केवल रात के संपर्क, बहुत छोटी कॉल, नए लगातार संपर्क, गतिविधि में उछाल, निष्क्रिय अंतराल):")
    if not total:
        a.text = a.L("No unusual patterns were detected by the rule-based checks.", "नियम-आधारित जाँच में कोई असामान्य पैटर्न नहीं मिला।")


def h_ip(a: Answer, case_id, tnums):
    if not db.query_one("SELECT 1 x FROM ipdr WHERE case_id=? LIMIT 1", (case_id,)):
        a.unsupported(tr("no_ipdr", a.lang))
        return
    if not a.p.ips:
        return h_apps(a, case_id, tnums)
    ip = a.p.ips[0]
    ts = a.p.point_time or a.p.start
    res = A.ip_lookup(case_id, ip, ts, a.p.port)
    if not res["total_rows_for_ip"]:
        a.unsupported(a.L(f"IP {ip} does not appear in the uploaded IPDR records.", f"IP {ip} अपलोड किए गए IPDR में नहीं मिला।"))
        return
    if not ts:
        subs = Counter(m["msisdn"] for m in res["other"])
        a.text = a.L(f"IP {ip} appears in {res['total_rows_for_ip']} IPDR sessions used by {len(subs)} subscriber(s). Add a timestamp and port to identify the specific subscriber (CGNAT IPs are shared).",
                     f"IP {ip} {res['total_rows_for_ip']} IPDR सेशन में {len(subs)} उपभोक्ताओं द्वारा उपयोग हुआ। विशिष्ट उपभोक्ता पहचानने के लिए समय और पोर्ट दें (CGNAT IP साझा होते हैं)।")
        for m, c in subs.most_common(8):
            a.bullet(f"{a.ctx.short(m or '?')}: {c} sessions", [e for e in res["other"] if e["msisdn"] == m], limit=3)
        return
    if res["strong"]:
        m = res["strong"][0]
        a.text = a.L(f"Match found: at {ts}, public IP {ip}" + (f" port {a.p.port}" if a.p.port else "") +
                     f" was allocated to subscriber {m['label']} (session {m['ts']} → {m['end']}, IMEI {m['imei']}).",
                     f"मिलान मिला: {ts} पर सार्वजनिक IP {ip}" + (f" पोर्ट {a.p.port}" if a.p.port else "") +
                     f" उपभोक्ता {m['label']} को आवंटित था (सेशन {m['ts']} → {m['end']}, IMEI {m['imei']})।")
        for m in res["strong"]:
            a.bullet(a.L(f"STRONG match (IP + port + time): {m['label']}, session {m['ts']} → {m['end']}, destination {m['dest_ip']}:{m['dest_port']} ({m['service']}), cell {m['cell']}",
                         f"मजबूत मिलान (IP + पोर्ट + समय): {m['label']}, सेशन {m['ts']} → {m['end']}, गंतव्य {m['dest_ip']}:{m['dest_port']} ({m['service']})"), [m])
            imei_targets = db.query("SELECT DISTINCT target FROM cdr WHERE case_id=? AND imei=?", (case_id, m["imei"]))
            if imei_targets:
                a.bullet(a.L(f"The session IMEI {m['imei']} also appears in the CDR of " + ", ".join(_who(a, r["target"]) for r in imei_targets),
                             f"सेशन का IMEI {m['imei']} इनके CDR में भी है: " + ", ".join(_who(a, r["target"]) for r in imei_targets)),
                         [a.ctx.ev(r) for r in db.query("SELECT * FROM cdr WHERE case_id=? AND imei=? ORDER BY ts LIMIT 2", (case_id, m["imei"]))])
    elif not a.p.port and res["other"]:
        subs = sorted({m["label"] for m in res["other"]})
        a.text = a.L(f"At {ts}, public IP {ip} was in use by {len(subs)} subscriber(s): {', '.join(subs)}. This is a shared (CGNAT) address, "
                     f"so the specific user cannot be identified without the source port. Ask the service provider for the source port.",
                     f"{ts} पर सार्वजनिक IP {ip} {len(subs)} उपभोक्ताओं द्वारा उपयोग में था: {', '.join(subs)}। यह साझा (CGNAT) IP है, "
                     f"इसलिए स्रोत पोर्ट के बिना विशिष्ट उपयोगकर्ता की पहचान संभव नहीं।")
    else:
        a.text = a.L(f"No session matches IP {ip}" + (f" with port {a.p.port}" if a.p.port else "") + f" at {ts}.",
                     f"{ts} पर IP {ip}" + (f" पोर्ट {a.p.port}" if a.p.port else "") + " से कोई सेशन मेल नहीं खाता।")
    others = res["other"]
    if others:
        a.bullet(a.L(f"{len(others)} {'other ' if res['strong'] else ''}session(s) used the same public IP around that time" +
                     (" but with a different port — under CGNAT these belong to other users and are excluded by port." if a.p.port else
                      " — without a port, these cannot be distinguished (CGNAT)."),
                     f"उसी समय {len(others)} अन्य सेशन ने भी यही IP उपयोग किया" + (" पर अलग पोर्ट से — ये अन्य उपयोगकर्ता हैं।" if a.p.port else " — पोर्ट के बिना इन्हें अलग नहीं किया जा सकता।")),
                 others, limit=6)
    rows = [[m["strength"], m["label"], m["ts"], m["end"], f"{m['public_ip']}:{m['public_port']}", f"{m['dest_ip']}:{m['dest_port']}",
             m["service"], m["imei"], f"{m['file']} #{m['row']}"] for m in res["strong"] + others]
    a.table = {"columns": ["Match", "Subscriber", "Start", "End", "Public IP:port", "Destination", "Service", "IMEI", "Source"], "rows": rows}
    a.filters = {"kind": "ipdr", "public_ip": ip}
    a.suggestions = [a.L(f"What apps did {res['strong'][0]['msisdn']} use?", f"{res['strong'][0]['msisdn']} ने कौन से ऐप उपयोग किए?")] if res["strong"] else []


def h_apps(a: Answer, case_id, tnums):
    if not db.query_one("SELECT 1 x FROM ipdr WHERE case_id=? LIMIT 1", (case_id,)):
        a.unsupported(tr("no_ipdr", a.lang))
        return
    subs = [r["msisdn"] for r in db.query("SELECT DISTINCT msisdn FROM ipdr WHERE case_id=?", (case_id,))]
    targets = [n for n in a.p.parties if n in subs]
    if a.p.parties and not targets:
        a.unsupported(a.L(f"No IPDR sessions are available for {', '.join(_who(a, n) for n in a.p.parties)}. IPDR is available for: {', '.join(_who(a, s) for s in subs[:6])}.",
                          f"{', '.join(_who(a, n) for n in a.p.parties)} के लिए IPDR उपलब्ध नहीं है। IPDR उपलब्ध: {', '.join(_who(a, s) for s in subs[:6])}।"))
        return
    if not targets:
        targets = [s for s in subs if s in a.ctx.suspects] or subs
    rows = []
    for t in targets:
        usage = A.app_usage(case_id, t, a.p.start, a.p.end)
        for u in usage[:8]:
            evs = [a.ctx.ev(r, "ipdr") for r in A.fetch_ipdr(case_id, ids=u["ids"][:3])]
            a.bullet(a.L(f"{u['label']} — {u['service']}: {u['sessions']} sessions ({u['night']} at night), {u['bytes'] / 1e6:.1f} MB, {u['first'][:16]} → {u['last'][:16]}",
                         f"{u['label']} — {u['service']}: {u['sessions']} सेशन ({u['night']} रात में), {u['bytes'] / 1e6:.1f} MB, {u['first'][:16]} → {u['last'][:16]}"), evs, 3)
            rows.append([u["label"], u["service"], u["sessions"], u["night"], round(u["bytes"] / 1e6, 1), u["first"], u["last"], ", ".join(u["dest_ips"][:3])])
    a.text = a.L(f"App / service usage indicators from IPDR destination IPs and ports ({_window_str(a.p)}). These are indicators based on known provider IP ranges and ports, not proof of a specific app.",
                 f"IPDR गंतव्य IP और पोर्ट से ऐप/सेवा उपयोग संकेतक ({_window_str(a.p)})। ये ज्ञात IP रेंज पर आधारित संकेत हैं, किसी ऐप का प्रमाण नहीं।")
    a.table = {"columns": ["Subscriber", "Service indicator", "Sessions", "Night", "MB", "First", "Last", "Destinations"], "rows": rows}
    a.filters = {"kind": "ipdr", "msisdn": targets[0]}


def h_explain_network(a: Answer, case_id, tnums):
    sel = [n for n in a.p.parties if n in tnums] or tnums
    net = A.network(case_id, sel)
    if not net["nodes"]:
        a.unsupported(tr("no_cdr", a.lang))
        return
    nodes = {n["id"]: n for n in net["nodes"]}
    common = sorted([n for n in net["nodes"] if n["type"] in ("common", "suspect") and n["id"] not in sel], key=lambda n: -n["degree"])
    links = [e for e in net["edges"] if e["source"] in sel and e["target"] in sel]
    a.text = a.L(
        f"The network graph has {len(net['nodes'])} nodes and {len(net['edges'])} links. Large dark nodes are target numbers (CDR uploaded); "
        f"orange nodes are common contacts linked to two or more targets; grey nodes are other frequent contacts. Edge thickness = number of communications; red edges = suspect-to-suspect links.",
        f"नेटवर्क ग्राफ में {len(net['nodes'])} नोड और {len(net['edges'])} लिंक हैं। बड़े गहरे नोड लक्ष्य नंबर हैं (CDR अपलोड); नारंगी नोड दो या अधिक लक्ष्यों से जुड़े कॉमन संपर्क हैं; "
        f"ग्रे नोड अन्य लगातार संपर्क हैं। रेखा की मोटाई = संचार की संख्या; लाल रेखाएँ = संदिग्ध-से-संदिग्ध संपर्क।")
    for e in sorted(links, key=lambda e: -e["weight"]):
        recs = A.fetch_cdr(case_id, target=e["source"], other=e["target"])
        a.bullet(a.L(f"Direct link {_who(a, e['source'])} ↔ {_who(a, e['target'])}: {e['weight']} records ({e['night']} at night)",
                     f"सीधा संपर्क {_who(a, e['source'])} ↔ {_who(a, e['target'])}: {e['weight']} रिकॉर्ड ({e['night']} रात में)"),
                 [a.ctx.ev(r) for r in recs[:3]])
    for n in common[:6]:
        connected = [e["source"] for e in net["edges"] if e["target"] == n["id"]]
        recs = A.fetch_cdr(case_id, other=n["id"])[:3]
        a.bullet(a.L(f"Bridge contact {a.ctx.short(n['id'])} connects {', '.join(_who(a, c) for c in connected)} — a possible intermediary worth examining",
                     f"सेतु संपर्क {a.ctx.short(n['id'])} इनको जोड़ता है: {', '.join(_who(a, c) for c in connected)} — संभावित मध्यस्थ, जाँच योग्य"),
                 [a.ctx.ev(r) for r in recs])
    deg = sorted([n for n in net["nodes"] if n["id"] in sel], key=lambda n: -n["degree"])
    if deg:
        a.bullet(a.L(f"Most connected target in the graph: {_who(a, deg[0]['id'])} ({deg[0]['degree']} links)",
                     f"ग्राफ में सबसे अधिक जुड़ा लक्ष्य: {_who(a, deg[0]['id'])} ({deg[0]['degree']} लिंक)"))
    a.suggestions = [a.L("Which numbers are common between the suspects?", "संदिग्धों के बीच कॉमन नंबर कौन से हैं?")]


def h_explain_activity(a: Answer, case_id, tnums):
    ts = _targets_for(a, tnums)
    if not ts:
        _check_party(a, case_id, a.p.parties[0], tnums)
        return
    a.text = a.L("The hourly activity chart shows how many records fall in each hour of the day; the daily chart shows volume per date.",
                 "घंटेवार चार्ट दिन के हर घंटे में रिकॉर्ड की संख्या दिखाता है; दैनिक चार्ट प्रति तारीख मात्रा दिखाता है।")
    for t in ts:
        act = A.activity(case_id, t)
        h = act["hourly"]
        total = sum(h) or 1
        peak = max(range(24), key=lambda i: h[i])
        night = sum(h[i] for i in list(range(22, 24)) + list(range(0, 6)))
        daily = act["daily"]
        busiest = max(daily, key=lambda d: d[1]) if daily else ("-", 0)
        recs = A.fetch_cdr(case_id, target=t, start=busiest[0] + " 00:00:00", end=busiest[0] + " 23:59:59")[:3]
        a.bullet(a.L(f"{_who(a, t)}: peak hour {peak:02d}:00–{peak:02d}:59 ({h[peak]} records); {100 * night / total:.0f}% of activity at night; busiest day {busiest[0]} ({busiest[1]} records)",
                     f"{_who(a, t)}: सबसे सक्रिय घंटा {peak:02d}:00 ({h[peak]} रिकॉर्ड); {100 * night / total:.0f}% गतिविधि रात में; सबसे सक्रिय दिन {busiest[0]} ({busiest[1]} रिकॉर्ड)"),
                 [a.ctx.ev(r) for r in recs])


HANDLERS = {
    "help": h_help, "guilt": h_guilt, "top": h_top, "common": h_common, "between": h_between, "window": h_window,
    "number": h_number, "first_last": h_first_last, "summary": h_summary, "night": h_night, "location": h_location,
    "colocation": h_colocation, "devices": h_devices, "gaps": h_gaps, "unusual": h_unusual, "ip": h_ip, "apps": h_apps,
    "explain_network": h_explain_network, "explain_activity": h_explain_activity, "unknown": h_unknown,
}


def _default_suggestions(ctx: A.Ctx, tnums: list[str], lang: str, n: int = 4) -> list[str]:
    t = tnums[0] if tnums else "9XXXXXXXXX"
    lab = ctx.suspects[t]["label"] if t in ctx.suspects else t
    t2 = tnums[1] if len(tnums) > 1 else t
    lab2 = ctx.suspects[t2]["label"] if t2 in ctx.suspects else t2
    en = [f"Who are the top 5 contacts of {lab}?", "Which numbers are common between the suspects?",
          f"Show calls between {lab} and {lab2} on 14 March", f"Where was {lab} on the night of 14 March?",
          "Show IMEI and SIM changes", "Give me a case summary", "When were the suspects at the same location?"]
    hi = [f"{lab} के सबसे ज्यादा संपर्क कौन हैं?", "संदिग्धों के बीच कॉमन नंबर कौन से हैं?",
          f"14 मार्च को {lab} और {lab2} के बीच कॉल दिखाओ", f"14 मार्च की रात {lab} कहाँ था?",
          "IMEI और सिम बदलाव दिखाओ", "केस का सारांश दो", "संदिग्ध एक साथ कहाँ थे?"]
    return (hi if lang == "hi" else en)[:n + 2]
