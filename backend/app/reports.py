"""Draft investigation reports (PDF / Excel) for officer review."""
from __future__ import annotations

import io
import json
from datetime import datetime

from . import analysis as A
from . import db

DRAFT_NOTE = ("DRAFT FOR OFFICER REVIEW. This report is generated automatically from the uploaded CDR/IPDR records. "
              "Automated observations are analytical leads, not investigative conclusions. Only findings marked "
              "'VERIFIED' have been reviewed by an officer. Verify every item against the referenced source file and row.")


def gather(case_id: int) -> dict:
    case = db.query_one("SELECT * FROM cases WHERE id=?", (case_id,))
    ov = A.overview(case_id)
    tnums = [t["target"] for t in ov["targets"]]
    contacts = {t: [c for c in A.top_contacts(case_id, t, limit=0) if c["standard"]][:10] for t in tnums}
    common = A.common_numbers(case_id, tnums) if len(tnums) >= 2 else {"common": [], "links": []}
    dev = A.devices(case_id)
    coloc = A.colocation(case_id, tnums) if len(tnums) >= 2 else []
    unusual = {t: A.unusual_patterns(case_id, t)[:8] for t in tnums}
    towers = {t: A.location_timeline(case_id, t)["towers"][:8] for t in tnums}
    ipdr = A.ipdr_summary(case_id)
    apps = A.app_usage(case_id)
    from . import towerdump
    tdump = towerdump.analyse(case_id, limit=60) if towerdump.has_dumps(case_id) else None
    findings = db.query("SELECT f.*, u.username creator, r.username reviewer FROM findings f LEFT JOIN users u ON u.id=f.created_by "
                        "LEFT JOIN users r ON r.id=f.reviewed_by WHERE f.case_id=? ORDER BY f.status='verified' DESC, f.id", (case_id,))
    for f in findings:
        f["evidence"] = json.loads(f["evidence_json"] or "[]")
    return {"case": case, "ov": ov, "contacts": contacts, "common": common, "dev": dev, "coloc": coloc,
            "unusual": unusual, "towers": towers, "ipdr": ipdr, "apps": apps, "findings": findings, "tdump": tdump,
            "generated": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}


def _ref(e: dict) -> str:
    return f"{e.get('file')} row {e.get('row')}"


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------
def build_pdf(case_id: int, user: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    d = gather(case_id)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm, topMargin=16 * mm,
                            bottomMargin=14 * mm, title=f"Investigation report - {d['case']['name']}")
    ss = getSampleStyleSheet()
    H1 = ParagraphStyle("h1", parent=ss["Heading1"], fontSize=16, textColor=colors.HexColor("#0f2a4a"))
    H2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=12.5, textColor=colors.HexColor("#0f2a4a"), spaceBefore=8)
    B = ParagraphStyle("b", parent=ss["BodyText"], fontSize=8.6, leading=11)
    S = ParagraphStyle("s", parent=B, fontSize=7.4, leading=9)
    WARN = ParagraphStyle("w", parent=B, backColor=colors.HexColor("#fff4e5"), borderColor=colors.HexColor("#f0a030"),
                          borderWidth=0.6, borderPadding=5, textColor=colors.HexColor("#6b3d00"))

    def P(t, st=S):
        return Paragraph(str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"), st)

    def table(header, rows, widths=None):
        data = [[P(h, ParagraphStyle("th", parent=S, textColor=colors.white, fontName="Helvetica-Bold")) for h in header]]
        data += [[P(c) for c in r] for r in rows] or [[P("— no data —")] + [P("")] * (len(header) - 1)]
        t = Table(data, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1d3d63")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f2f5f9")]),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c5cfdb")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ]))
        return t

    def on_page(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#8a1c1c"))
        canvas.drawString(14 * mm, 8 * mm, "CONFIDENTIAL - LAW ENFORCEMENT USE ONLY - DRAFT FOR OFFICER REVIEW")
        canvas.setFillColor(colors.grey)
        canvas.drawRightString(landscape(A4)[0] - 14 * mm, 8 * mm, f"{d['case']['name']}  |  page {doc_.page}  |  generated {d['generated']} by {user['username']}")
        canvas.restoreState()

    c, ov = d["case"], d["ov"]
    st = []
    st.append(P(f"Investigation Report (Draft) — {c['name']}", H1))
    st.append(P(f"FIR / Ref: {c.get('fir_no') or '-'}    |    Generated: {d['generated']}    |    Prepared by: {user.get('full_name') or user['username']} ({user['role']})", B))
    if c.get("description"):
        st.append(P(c["description"], B))
    st.append(Spacer(1, 4))
    st.append(P(DRAFT_NOTE, WARN))

    st.append(P("1. Evidence files (integrity)", H2))
    st.append(table(["#", "File", "Type", "Format / profile", "Rows", "Imported", "Rejected", "Target", "SHA-256", "Uploaded"],
                    [[f["id"], f["filename"], f["kind"].upper(), f["profile"] or "auto", f["rows_total"], f["rows_imported"],
                      f["rows_rejected"], f["target_number"] or "-", f["sha256"][:24] + "…", f["uploaded_at"]] for f in ov["files"]],
                    [8 * mm, 52 * mm, 12 * mm, 40 * mm, 13 * mm, 15 * mm, 15 * mm, 30 * mm, 45 * mm, 32 * mm]))

    st.append(P("2. Suspects and CDR profile", H2))
    st.append(table(["Target", "Records", "Calls", "SMS", "Talk time", "Contacts", "In/Out", "Night %", "First", "Last", "IMEI(s)", "IMSI(s)"],
                    [[s["display"], s["records"], s["voice_calls"], s["sms"], A.fmt_dur(s["total_duration"]), s["unique_contacts"],
                      f"{s['incoming']}/{s['outgoing']}", s["night_pct"], s["first_ts"], s["last_ts"], ", ".join(s["imeis"]),
                      ", ".join(s["imsis"])] for s in ov["targets"]]))

    st.append(P("3. Verified findings and pending AI observations", H2))
    if d["findings"]:
        st.append(table(["#", "Status", "Statement", "Evidence references", "Raised by", "Reviewed by / note"],
                        [[f["id"], f["status"].upper(), f["statement"], "; ".join(_ref(e) for e in f["evidence"][:8]),
                          f"{f['creator']} {f['created_at']}", f"{f['reviewer'] or '-'} {f['reviewed_at'] or ''} {f['review_note'] or ''}"]
                         for f in d["findings"]], [8 * mm, 18 * mm, 95 * mm, 70 * mm, 30 * mm, 46 * mm]))
    else:
        st.append(P("No findings have been recorded yet.", B))

    st.append(P("4. Automatically detected patterns (leads requiring verification)", H2))
    st.append(table(["Type", "Observation", "Detail", "Evidence"],
                    [[h["type"], h["title"], h["detail"], "; ".join(_ref(e) for e in h["evidence"][:4])] for h in ov["highlights"]],
                    [20 * mm, 70 * mm, 100 * mm, 77 * mm]))

    st.append(PageBreak())
    st.append(P("5. Frequent contacts (per target)", H2))
    for t, items in d["contacts"].items():
        st.append(P(A.Ctx(case_id).label(t), B))
        st.append(table(["Contact", "Total", "Calls", "SMS", "Talk time", "In/Out", "Night", "First", "Last", "Linked targets"],
                        [[c["other_label"], c["total"], c["calls"], c["sms"], A.fmt_dur(c["duration"]), f"{c['incoming']}/{c['outgoing']}",
                          c["night"], c["first_ts"], c["last_ts"], c["common_with"]] for c in items]))
        st.append(Spacer(1, 4))

    st.append(P("6. Cross-suspect correlation", H2))
    st.append(table(["Common number", "Targets", "Records", "Per target"],
                    [[x["label"], x["targets"], x["total"], "; ".join(f"{p['target_label']}: {p['count']} ({p['first'][:16]} → {p['last'][:16]})" for p in x["per_target"])]
                     for x in d["common"]["common"]], [50 * mm, 18 * mm, 18 * mm, 181 * mm]))
    st.append(Spacer(1, 4))
    st.append(table(["Link", "Communications", "Night", "Talk time", "First", "Last"],
                    [[f"{l['a_label']} ↔ {l['b_label']}", l["communications"], l["night"], A.fmt_dur(l["duration"]), l["first"], l["last"]]
                     for l in d["common"]["links"]]))

    st.append(P("7. Location — most used towers and co-location", H2))
    for t, tw in d["towers"].items():
        st.append(P(A.Ctx(case_id).label(t), B))
        st.append(table(["Cell ID", "Address", "Records", "Days", "Night", "First", "Last"],
                        [[x["cell"], x["address"] or "-", x["count"], x["days"], x["night"], x["first"], x["last"]] for x in tw]))
    st.append(Spacer(1, 4))
    st.append(table(["Targets", "From", "To", "Area", "Min distance km", "Evidence"],
                    [[f"{e['a_label']} & {e['b_label']}", e["start"], e["end"], e["place"], "approx." if e.get("approx") else e["min_km"],
                      "; ".join(_ref(x) for x in e["evidence"][:3])] for e in d["coloc"]]))

    st.append(P("8. Device (IMEI / IMSI) changes", H2))
    st.append(table(["Target", "Type", "From", "To", "Last old", "First new", "Evidence"],
                    [[x["target_label"], x["type"], x["from"], x["to"], x["last_old_ts"], x["ts"], "; ".join(_ref(e) for e in x["evidence"])]
                     for x in d["dev"]["changes"]]))
    st.append(Spacer(1, 4))
    st.append(table(["Shared IMEI", "Used by"],
                    [[s["imei"], "; ".join(f"{n['label']} {n['first']} → {n['last']} ({n['source']})" for n in s["numbers"])] for s in d["dev"]["shared_imei"]],
                    [45 * mm, 222 * mm]))

    st.append(P("9. Unusual patterns and night activity", H2))
    st.append(table(["Target", "Severity", "Pattern", "Detail", "Evidence"],
                    [[A.Ctx(case_id).short(t), u["severity"], u["title"], u["detail"], "; ".join(_ref(e) for e in u["evidence"][:3])]
                     for t, us in d["unusual"].items() for u in us], [35 * mm, 16 * mm, 70 * mm, 80 * mm, 66 * mm]))

    st.append(P("10. IPDR — subscribers and app / service usage indicators", H2))
    st.append(table(["Subscriber", "Sessions", "First", "Last", "Public IPs", "IMEI(s)", "IMEI also in CDR of"],
                    [[s["label"], s["sessions"], s["first"], s["last"], s["ips"], ", ".join(s["imeis"]), ", ".join(s["imei_in_cdr"]) or "-"]
                     for s in d["ipdr"]["subscribers"]]))
    st.append(Spacer(1, 4))
    st.append(table(["Subscriber", "Service indicator", "Sessions", "Night", "MB", "First", "Last"],
                    [[u["label"], u["service"], u["sessions"], u["night"], round(u["bytes"] / 1e6, 1), u["first"], u["last"]]
                     for u in d["apps"] if u["label"] in {s["label"] for s in d["ipdr"]["subscribers"] if s["is_suspect"]}]))

    if d["tdump"]:
        td = d["tdump"]
        st.append(P("11. Tower dumps — numbers present at the sites", H2))
        st.append(P("Presence in a tower dump places a phone within the coverage of that cell during the window only; it is a "
                    "lead for verification, not proof of presence at an exact spot.", B))
        st.append(table(["Dump file", "Site / address", "Window", "Records", "Unique numbers"],
                        [[x["file"], x["address"] or "-", f"{x['first']} → {x['last']}", x["records"], x["unique_numbers"]] for x in td["dumps"]]))
        st.append(Spacer(1, 4))
        st.append(table(["Number", "Why it matters", "On site", "Dumps", "Evidence"],
                        [[l["label"], "; ".join(x["text"] for x in l["reasons"])[:300], f"{l['first']} → {l['last']}", l["dump_count"],
                          "; ".join(_ref(e) for e in l["evidence"][:3])] for l in td["case_links"][:40]],
                        [35 * mm, 110 * mm, 55 * mm, 14 * mm, 53 * mm]))
        st.append(Spacer(1, 4))
        st.append(table(["Number in 2+ dumps", "Dumps", "Records", "First", "Last", "Evidence"],
                        [[m["label"], m["dump_count"], m["records"], m["first"], m["last"], "; ".join(_ref(e) for e in m["evidence"][:3])]
                         for m in td["multi_dump"][:40]]))

    st.append(Spacer(1, 10))
    st.append(P("Officer certification: I have reviewed the verified findings above against the source records.", B))
    st.append(Spacer(1, 18))
    st.append(P("Name / Rank: ____________________________    Signature: ____________________    Date: ______________", B))
    doc.build(st, onFirstPage=on_page, onLaterPages=on_page)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------
def build_xlsx(case_id: int, user: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    d = gather(case_id)
    wb = Workbook()
    head_fill = PatternFill("solid", fgColor="1D3D63")
    head_font = Font(color="FFFFFF", bold=True)

    def sheet(title, header, rows, first=False):
        ws = wb.active if first else wb.create_sheet()
        ws.title = title[:31]
        ws.append(header)
        for c in ws[1]:
            c.fill, c.font = head_fill, head_font
            c.alignment = Alignment(wrap_text=True, vertical="top")
        for r in rows:
            ws.append([("" if v is None else v) for v in r])
        for i, h in enumerate(header, 1):
            width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows[:200] if i - 1 < len(r)]) + 2
            ws.column_dimensions[get_column_letter(i)].width = min(max(width, 8), 60)
        ws.freeze_panes = "A2"
        if rows:
            ws.auto_filter.ref = ws.dimensions
        return ws

    c, ov = d["case"], d["ov"]
    ws = sheet("Summary", ["Field", "Value"], [
        ["Case", c["name"]], ["FIR / Ref", c.get("fir_no") or ""], ["Description", c.get("description") or ""],
        ["Generated", d["generated"]], ["Generated by", f"{user['username']} ({user['role']})"],
        ["CDR records", ov["counts"]["cdr"]], ["IPDR sessions", ov["counts"]["ipdr"]], ["Cell sites", ov["counts"]["towers"]], ["Tower-dump records", ov["counts"].get("tdump", 0)],
        ["Notice", DRAFT_NOTE]], first=True)
    ws.column_dimensions["B"].width = 110
    for row in ws.iter_rows(min_row=2):
        row[1].alignment = Alignment(wrap_text=True, vertical="top")

    sheet("Files", ["ID", "File", "Type", "Profile", "Rows", "Imported", "Rejected", "Target", "SHA-256", "Uploaded"],
          [[f["id"], f["filename"], f["kind"], f["profile"], f["rows_total"], f["rows_imported"], f["rows_rejected"],
            f["target_number"], f["sha256"], f["uploaded_at"]] for f in ov["files"]])
    sheet("Targets", ["Target", "Records", "Calls", "SMS", "Talk time (s)", "Contacts", "Incoming", "Outgoing", "Night %", "First", "Last", "IMEIs", "IMSIs"],
          [[s["display"], s["records"], s["voice_calls"], s["sms"], s["total_duration"], s["unique_contacts"], s["incoming"],
            s["outgoing"], s["night_pct"], s["first_ts"], s["last_ts"], ", ".join(s["imeis"]), ", ".join(s["imsis"])] for s in ov["targets"]])
    sheet("Findings", ["ID", "Status", "Statement", "Question", "Evidence", "Raised by", "Raised at", "Reviewed by", "Reviewed at", "Review note"],
          [[f["id"], f["status"].upper(), f["statement"], f["question"], "; ".join(_ref(e) for e in f["evidence"]), f["creator"],
            f["created_at"], f["reviewer"], f["reviewed_at"], f["review_note"]] for f in d["findings"]])
    sheet("Auto patterns", ["Type", "Severity", "Observation", "Detail", "Evidence"],
          [[h["type"], h["severity"], h["title"], h["detail"], "; ".join(_ref(e) for e in h["evidence"][:6])] for h in ov["highlights"]])
    sheet("Top contacts", ["Target", "Contact", "Total", "Calls", "SMS", "Talk time (s)", "Incoming", "Outgoing", "Night", "First", "Last", "Linked targets"],
          [[A.Ctx(case_id).short(t), x["other_label"], x["total"], x["calls"], x["sms"], x["duration"], x["incoming"], x["outgoing"],
            x["night"], x["first_ts"], x["last_ts"], x["common_with"]] for t, items in d["contacts"].items() for x in items])
    sheet("Common numbers", ["Number", "Target", "Records", "Talk time (s)", "Night", "First", "Last"],
          [[x["label"], p["target_label"], p["count"], p["duration"], p["night"], p["first"], p["last"]]
           for x in d["common"]["common"] for p in x["per_target"]])
    sheet("Suspect links", ["A", "B", "Communications", "Night", "Talk time (s)", "First", "Last"],
          [[l["a_label"], l["b_label"], l["communications"], l["night"], l["duration"], l["first"], l["last"]] for l in d["common"]["links"]])
    sheet("Co-location", ["A", "B", "From", "To", "Area", "Min km", "Evidence"],
          [[e["a_label"], e["b_label"], e["start"], e["end"], e["place"], "approx. (PIN/locality)" if e.get("approx") else e["min_km"], "; ".join(_ref(x) for x in e["evidence"][:6])] for e in d["coloc"]])
    sheet("Device changes", ["Target", "Type", "From", "To", "Last old", "First new", "Evidence"],
          [[x["target_label"], x["type"], x["from"], x["to"], x["last_old_ts"], x["ts"], "; ".join(_ref(e) for e in x["evidence"])] for x in d["dev"]["changes"]]
          + [[n["label"], "Shared IMEI", s["imei"], "", n["first"], n["last"], n["source"]] for s in d["dev"]["shared_imei"] for n in s["numbers"]])
    sheet("Unusual patterns", ["Target", "Severity", "Pattern", "Detail", "Evidence"],
          [[A.Ctx(case_id).short(t), u["severity"], u["title"], u["detail"], "; ".join(_ref(e) for e in u["evidence"][:6])]
           for t, us in d["unusual"].items() for u in us])
    if d["tdump"]:
        td = d["tdump"]
        sheet("Tower dump - linked", ["Number", "Why it matters", "First on site", "Last on site", "Dumps", "Records", "Evidence"],
              [[l["label"], "; ".join(x["text"] for x in l["reasons"]), l["first"], l["last"], l["dump_count"], l["records"],
                "; ".join(_ref(e) for e in l["evidence"][:6])] for l in td["case_links"]])
        sheet("Tower dump - multi", ["Number", "Dumps", "Records", "First", "Last", "IMEI(s)", "Seen in"],
              [[m["label"], m["dump_count"], m["records"], m["first"], m["last"], ", ".join(m["imeis"]),
                "; ".join(f"{x['file']} {x['first']}" for x in m["per_dump"])] for m in td["multi_dump"]])
    tw_rows = []
    for t in d["towers"]:
        for s in A.location_timeline(case_id, t)["stays"]:
            tw_rows.append([A.Ctx(case_id).short(t), s["start"], s["end"], s["cell"], s["address"], s["lat"], s["lon"], s["count"], f"{s['file']} row {s['row']}"])
    sheet("Tower timeline", ["Target", "From", "To", "Cell ID", "Address", "Lat", "Lon", "Records", "Source"], tw_rows)
    sheet("IPDR usage", ["Subscriber", "Service indicator", "Sessions", "Night", "Bytes", "First", "Last", "Destinations"],
          [[u["label"], u["service"], u["sessions"], u["night"], u["bytes"], u["first"], u["last"], ", ".join(u["dest_ips"])] for u in d["apps"]])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
