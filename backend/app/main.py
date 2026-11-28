"""FastAPI application: REST API + static frontend."""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import analysis as A
from . import audit, auth, db, importer, mapping, reports
from .assistant import engine, llm

@asynccontextmanager
async def lifespan(_app):
    db.init_db()
    from .seed import ensure_default_users
    ensure_default_users()
    yield


app = FastAPI(title="CDR / IPDR Analysis Tool with AI Investigation Assistant", version="1.0.0", lifespan=lifespan)
MAX_UPLOAD_MB = int(os.environ.get("CDR_MAX_UPLOAD_MB", "50"))
ALLOWED_EXT = {".csv", ".txt", ".tsv", ".xlsx", ".xlsm", ".xls"}
FRONTEND_DIST = os.environ.get("CDR_FRONTEND_DIST", os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "dist"))


# ---------------------------------------------------------------------------
# Middleware: security headers + activity audit for API calls
# ---------------------------------------------------------------------------
SKIP_AUDIT = re.compile(r"^/api/(auth/me|audit|health)")


# Same-origin scripts/API only; map tiles from OpenStreetMap; inline styles are needed by Leaflet/Chart.js.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob: https://*.tile.openstreetmap.org; connect-src 'self'; "
       "font-src 'self' data:; object-src 'none'; base-uri 'self'; form-action 'self'")


@app.middleware("http")
async def security_and_audit(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
        user = getattr(request.state, "user", None)
        if user and not getattr(request.state, "audited", False) and not SKIP_AUDIT.match(path) and response.status_code < 400:
            m = re.match(r"^/api/cases/(\d+)", path)
            q = {k: v for k, v in request.query_params.items() if k != "token"}
            action = request.method + " " + re.sub(r"/\d+", "/{id}", path)
            try:
                audit.log(request, user, action, int(m.group(1)) if m else None, q or None)
            except Exception:
                pass
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = CSP
    return response


def mark_audited(request: Request):
    request.state.audited = True


# ---------------------------------------------------------------------------
# Auth & users
# ---------------------------------------------------------------------------
class LoginIn(BaseModel):
    username: str
    password: str


@app.get("/api/health")
def health():
    return {"ok": True, "llm_router": llm.enabled()}


@app.post("/api/auth/login")
def api_login(body: LoginIn, request: Request):
    try:
        token, user = auth.login(body.username.strip(), body.password)
    except HTTPException as e:
        audit.log(request, {"id": None, "username": body.username}, "login_failed", details=e.detail)
        raise
    audit.log(request, user, "login")
    return {"token": token, "user": user}


@app.post("/api/auth/logout")
def api_logout(request: Request, user=Depends(auth.current_user)):
    auth.logout(user["token"])
    audit.log(request, user, "logout")
    mark_audited(request)
    return {"ok": True}


@app.get("/api/auth/me")
def api_me(user=Depends(auth.current_user)):
    return {k: v for k, v in user.items() if k != "token"}


class UserIn(BaseModel):
    username: str = Field(min_length=3, max_length=40)
    password: str = Field(min_length=8)
    role: str
    full_name: str = ""


@app.get("/api/users")
def list_users(user=Depends(auth.require("manage_users"))):
    return db.query("SELECT id, username, full_name, role, active, created_at FROM users ORDER BY id")


@app.post("/api/users")
def create_user(body: UserIn, request: Request, user=Depends(auth.require("manage_users"))):
    if db.query_one("SELECT 1 x FROM users WHERE username=?", (body.username,)):
        raise HTTPException(400, "Username already exists")
    try:
        uid = auth.create_user(body.username, body.password, body.role, body.full_name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    audit.log(request, user, "user_create", details={"username": body.username, "role": body.role})
    mark_audited(request)
    return {"id": uid}


class UserPatch(BaseModel):
    role: str | None = None
    active: bool | None = None
    password: str | None = Field(default=None, min_length=8)


@app.patch("/api/users/{uid}")
def patch_user(uid: int, body: UserPatch, request: Request, user=Depends(auth.require("manage_users"))):
    if body.role:
        if body.role not in auth.ROLE_PERMS:
            raise HTTPException(400, "invalid role")
        db.execute("UPDATE users SET role=? WHERE id=?", (body.role, uid))
    if body.active is not None:
        if uid == user["id"] and not body.active:
            raise HTTPException(400, "You cannot deactivate your own account")
        db.execute("UPDATE users SET active=? WHERE id=?", (1 if body.active else 0, uid))
        if not body.active:
            db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    if body.password:
        db.execute("UPDATE users SET pw_hash=? WHERE id=?", (auth.hash_password(body.password), uid))
    audit.log(request, user, "user_update", details={"user_id": uid, **body.model_dump(exclude={"password"}, exclude_none=True),
                                                     "password_changed": bool(body.password)})
    mark_audited(request)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Cases & suspects
# ---------------------------------------------------------------------------
class CaseIn(BaseModel):
    name: str = Field(min_length=2)
    fir_no: str = ""
    description: str = ""
    incident_start: str | None = None
    incident_end: str | None = None


@app.get("/api/cases")
def list_cases(user=Depends(auth.current_user)):
    base = ("SELECT c.*, u.username created_by_name, (SELECT COUNT(*) FROM files f WHERE f.case_id=c.id) files, "
            "(SELECT COUNT(*) FROM cdr WHERE cdr.case_id=c.id) cdr_records, "
            "(SELECT COUNT(*) FROM ipdr WHERE ipdr.case_id=c.id) ipdr_records, "
            "(SELECT COUNT(*) FROM suspects s WHERE s.case_id=c.id) suspects "
            "FROM cases c LEFT JOIN users u ON u.id=c.created_by")
    if user["role"] == "admin":
        return db.query(base + " ORDER BY c.id DESC")
    return db.query(base + " WHERE c.id IN (SELECT case_id FROM case_members WHERE user_id=?) ORDER BY c.id DESC", (user["id"],))


@app.post("/api/cases")
def create_case(body: CaseIn, request: Request, user=Depends(auth.require("write"))):
    cid = db.execute("INSERT INTO cases (name, fir_no, description, incident_start, incident_end, created_by) VALUES (?,?,?,?,?,?)",
                     (body.name, body.fir_no, body.description, body.incident_start, body.incident_end, user["id"]))
    db.execute("INSERT INTO case_members (case_id, user_id) VALUES (?,?)", (cid, user["id"]))
    audit.log(request, user, "case_create", cid, {"name": body.name})
    mark_audited(request)
    return {"id": cid}


@app.get("/api/cases/{cid}")
def get_case(cid: int, user=Depends(auth.current_user)):
    case = auth.check_case_access(user, cid)
    case["members"] = db.query("SELECT u.id, u.username, u.full_name, u.role FROM case_members m JOIN users u ON u.id=m.user_id WHERE m.case_id=?", (cid,))
    case["suspects"] = db.query("SELECT * FROM suspects WHERE case_id=? ORDER BY label", (cid,))
    return case


@app.delete("/api/cases/{cid}")
def delete_case(cid: int, request: Request, user=Depends(auth.require("manage_users"))):
    auth.check_case_access(user, cid)
    db.execute("DELETE FROM cases WHERE id=?", (cid,))
    shutil.rmtree(os.path.join(db.UPLOAD_DIR, str(cid)), ignore_errors=True)
    audit.log(request, user, "case_delete", cid)
    mark_audited(request)
    return {"ok": True}


class MemberIn(BaseModel):
    user_id: int


@app.post("/api/cases/{cid}/members")
def add_member(cid: int, body: MemberIn, request: Request, user=Depends(auth.require("manage_users"))):
    auth.check_case_access(user, cid)
    db.execute("INSERT OR IGNORE INTO case_members (case_id, user_id) VALUES (?,?)", (cid, body.user_id))
    audit.log(request, user, "case_member_add", cid, {"user_id": body.user_id})
    mark_audited(request)
    return {"ok": True}


class SuspectIn(BaseModel):
    label: str = Field(min_length=1, max_length=20)
    name: str = ""
    number: str
    notes: str = ""


@app.post("/api/cases/{cid}/suspects")
def add_suspect(cid: int, body: SuspectIn, request: Request, user=Depends(auth.require("write"))):
    auth.check_case_access(user, cid)
    from .normalize import norm_number
    num, kind = norm_number(body.number)
    if kind not in ("mobile", "landline"):
        raise HTTPException(400, "Enter a valid 10-digit number")
    try:
        sid = db.execute("INSERT INTO suspects (case_id, label, name, number, notes) VALUES (?,?,?,?,?)",
                         (cid, body.label.strip(), body.name.strip(), num, body.notes))
    except Exception:
        raise HTTPException(400, "This number is already a suspect in the case")
    audit.log(request, user, "suspect_add", cid, {"label": body.label, "number": num})
    mark_audited(request)
    return {"id": sid}


@app.delete("/api/cases/{cid}/suspects/{sid}")
def del_suspect(cid: int, sid: int, request: Request, user=Depends(auth.require("write"))):
    auth.check_case_access(user, cid)
    db.execute("DELETE FROM suspects WHERE id=? AND case_id=?", (sid, cid))
    audit.log(request, user, "suspect_delete", cid, {"id": sid})
    mark_audited(request)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------
def _pending_path(cid: int, token: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,64}\.[a-z]{3,4}", token):
        raise HTTPException(400, "Invalid upload token")
    p = os.path.join(db.UPLOAD_DIR, str(cid), "pending", token)
    if not os.path.exists(p):
        raise HTTPException(404, "Upload not found - please upload the file again")
    return p


@app.post("/api/cases/{cid}/upload")
async def upload(cid: int, request: Request, file: UploadFile = File(...), user=Depends(auth.require("write"))):
    auth.check_case_access(user, cid)
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(400, f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(ALLOWED_EXT))}")
    folder = os.path.join(db.UPLOAD_DIR, str(cid), "pending")
    os.makedirs(folder, exist_ok=True)
    token = secrets.token_urlsafe(18) + ext
    path = os.path.join(folder, token)
    size = 0
    with open(path, "wb") as f:
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD_MB << 20:
                f.close()
                os.remove(path)
                raise HTTPException(413, f"File larger than {MAX_UPLOAD_MB} MB")
            f.write(chunk)
    os.chmod(path, 0o600)
    try:
        prev = importer.preview(path)
    except Exception as e:
        os.remove(path)
        raise HTTPException(400, f"Could not read file: {e}")
    audit.log(request, user, "file_upload", cid, {"filename": file.filename, "bytes": size})
    mark_audited(request)
    return {"token": token, "filename": file.filename, **prev}


class PreviewIn(BaseModel):
    token: str
    kind: str | None = None
    header_row: int | None = None


@app.post("/api/cases/{cid}/preview")
def re_preview(cid: int, body: PreviewIn, user=Depends(auth.require("write"))):
    auth.check_case_access(user, cid)
    return importer.preview(_pending_path(cid, body.token), body.kind, body.header_row)


class ImportIn(BaseModel):
    token: str
    filename: str
    kind: str
    mapping: dict[str, str]
    header_row: int
    profile: str | None = None
    target_number: str | None = None
    save_profile_as: str | None = None


@app.post("/api/cases/{cid}/import")
def do_import(cid: int, body: ImportIn, request: Request, user=Depends(auth.require("write"))):
    auth.check_case_access(user, cid)
    if body.kind not in ("cdr", "ipdr", "tower", "towerdump"):
        raise HTTPException(400, "kind must be cdr, ipdr, tower or towerdump")
    src = _pending_path(cid, body.token)
    final_dir = os.path.join(db.UPLOAD_DIR, str(cid))
    final = os.path.join(final_dir, body.token)
    shutil.move(src, final)
    col_map = {h: f for h, f in body.mapping.items() if f}
    try:
        rep = importer.import_file(cid, final, body.filename, body.kind, col_map, body.header_row, user["id"],
                                   body.profile, body.target_number)
    except ValueError as e:
        shutil.move(final, src)
        raise HTTPException(400, str(e))
    if body.save_profile_as:
        db.execute("INSERT OR REPLACE INTO mapping_profiles (name, kind, mapping_json, created_by) VALUES (?,?,?,?)",
                   (body.save_profile_as, body.kind, json.dumps(col_map), user["id"]))
    audit.log(request, user, "file_import", cid, {"filename": body.filename, "kind": body.kind, "imported": rep["rows_imported"],
                                                  "rejected": rep["rows_rejected"], "sha256": rep["sha256"]})
    mark_audited(request)
    return rep


@app.get("/api/profiles")
def profiles(user=Depends(auth.current_user)):
    return mapping.all_profiles()


@app.get("/api/cases/{cid}/files")
def list_files(cid: int, user=Depends(auth.current_user)):
    auth.check_case_access(user, cid)
    rows = db.query("SELECT f.*, u.username uploaded_by_name FROM files f LEFT JOIN users u ON u.id=f.uploaded_by WHERE case_id=? ORDER BY f.id", (cid,))
    for r in rows:
        r["report"] = json.loads(r.pop("report_json") or "{}")
        r.pop("stored_path", None)
    return rows


@app.delete("/api/cases/{cid}/files/{fid}")
def delete_file(cid: int, fid: int, request: Request, user=Depends(auth.require("write"))):
    auth.check_case_access(user, cid)
    f = db.query_one("SELECT * FROM files WHERE id=? AND case_id=?", (fid, cid))
    if not f:
        raise HTTPException(404, "File not found")
    db.execute("DELETE FROM files WHERE id=?", (fid,))
    if f["stored_path"] and os.path.exists(f["stored_path"]):
        os.remove(f["stored_path"])
    importer.resolve_locations(cid)
    audit.log(request, user, "file_delete", cid, {"filename": f["filename"], "sha256": f["sha256"]})
    mark_audited(request)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------
def _case(cid: int, user=Depends(auth.current_user)):
    auth.check_case_access(user, cid)
    return cid


def _list(v: str | None) -> list[str] | None:
    return [x for x in (v or "").split(",") if x] or None


@app.get("/api/cases/{cid}/overview")
def api_overview(cid: int = Depends(_case)):
    return A.overview(cid)


@app.get("/api/cases/{cid}/targets")
def api_targets(cid: int = Depends(_case)):
    return A.targets(cid)


@app.get("/api/cases/{cid}/contacts")
def api_contacts(cid: int = Depends(_case), target: str | None = None, limit: int = 25, by: str = "count",
                 start: str | None = None, end: str | None = None):
    items = A.top_contacts(cid, target, limit, start, end, by if by in ("count", "duration", "calls") else "count")
    for i in items:
        i.pop("ids", None)
    return items


@app.get("/api/cases/{cid}/activity")
def api_activity(cid: int = Depends(_case), target: str | None = None, start: str | None = None, end: str | None = None):
    return A.activity(cid, target, start, end)


@app.get("/api/cases/{cid}/summary")
def api_summary(cid: int = Depends(_case), target: str = Query(...), start: str | None = None, end: str | None = None):
    return A.target_summary(cid, target, start, end)


@app.get("/api/cases/{cid}/patterns")
def api_patterns(cid: int = Depends(_case), target: str = Query(...)):
    return A.unusual_patterns(cid, target)


@app.get("/api/cases/{cid}/common")
def api_common(cid: int = Depends(_case), targets: str | None = None, min_targets: int = 2):
    return A.common_numbers(cid, _list(targets), min_targets)


@app.get("/api/cases/{cid}/network")
def api_network(cid: int = Depends(_case), targets: str | None = None, min_weight: int = 3, max_contacts: int = 12):
    return A.network(cid, _list(targets), min_weight, max_contacts)


@app.get("/api/cases/{cid}/location")
def api_location(cid: int = Depends(_case), target: str = Query(...), start: str | None = None, end: str | None = None):
    return A.location_timeline(cid, target, start, end)


@app.get("/api/cases/{cid}/colocation")
def api_colocation(cid: int = Depends(_case), targets: str | None = None, window: int = 30, radius: float = 1.0,
                   start: str | None = None, end: str | None = None):
    return A.colocation(cid, _list(targets), window, radius, start, end)


@app.get("/api/cases/{cid}/towers")
def api_towers(cid: int = Depends(_case)):
    return db.query("SELECT cell_id, lat, lon, address, operator FROM towers WHERE case_id=?", (cid,))


@app.get("/api/cases/{cid}/devices")
def api_devices(cid: int = Depends(_case), target: str | None = None):
    return A.devices(cid, target)


@app.get("/api/cases/{cid}/ipdr/summary")
def api_ipdr_summary(cid: int = Depends(_case)):
    return A.ipdr_summary(cid)


@app.get("/api/cases/{cid}/ipdr/lookup")
def api_ipdr_lookup(request: Request, cid: int = Depends(_case), ip: str = Query(...), ts: str | None = None,
                    port: int | None = None, tolerance: int = 60):
    ts = ts.replace("T", " ") if ts else None
    if ts and len(ts) == 16:
        ts += ":00"
    return A.ip_lookup(cid, ip.strip(), ts, port, tolerance)


@app.get("/api/cases/{cid}/ipdr/apps")
def api_ipdr_apps(cid: int = Depends(_case), msisdn: str | None = None, start: str | None = None, end: str | None = None):
    out = A.app_usage(cid, msisdn, start, end)
    for o in out:
        o.pop("ids", None)
    return out


@app.get("/api/cases/{cid}/towerdump")
def api_towerdump(cid: int = Depends(_case), start: str | None = None, end: str | None = None, min_dumps: int = 2):
    from . import towerdump
    return towerdump.analyse(cid, start.replace("T", " ") if start else None, end.replace("T", " ") if end else None,
                             max(2, min_dumps))


@app.get("/api/cases/{cid}/records")
def api_records(cid: int = Depends(_case), kind: str = "cdr", target: str | None = None, other: str | None = None,
                q: str | None = None, start: str | None = None, end: str | None = None, direction: str | None = None,
                service: str | None = None, cell: str | None = None, imei: str | None = None, night: bool = False,
                tod: str | None = None, file_id: int | None = None, ids: str | None = None, public_ip: str | None = None,
                msisdn: str | None = None, page: int = 1, page_size: int = 50):
    page_size = max(1, min(page_size, 500))
    names = A.file_names(cid)
    where, p = ["case_id=?"], [cid]
    id_list = [int(x) for x in (ids or "").split(",") if x.strip().isdigit()]
    if kind == "ipdr":
        tscol = "start_ts"
        if msisdn:
            where.append("msisdn=?"); p.append(msisdn)
        if public_ip:
            where.append("(public_ip=? OR private_ip=? OR dest_ip=?)"); p += [public_ip] * 3
        if q:
            where.append("(msisdn LIKE ? OR public_ip LIKE ? OR dest_ip LIKE ? OR service LIKE ? OR imei LIKE ?)"); p += [f"%{q}%"] * 5
        if imei:
            where.append("imei=?"); p.append(imei)
        table = "ipdr"
    elif kind == "tdump":
        tscol, table = "ts", "tdump"
        if target:
            where.append("a_party=?"); p.append(target)
        if other:
            where.append("b_party LIKE ?"); p.append(f"%{other}%")
        if q:
            where.append("(a_party LIKE ? OR b_party LIKE ? OR cell_id LIKE ? OR imei LIKE ? OR address LIKE ?)"); p += [f"%{q}%"] * 5
        if cell:
            where.append("cell_id=?"); p.append(cell)
        if imei:
            where.append("imei=?"); p.append(imei)
    else:
        tscol = "ts"
        table = "cdr"
        if target:
            where.append("target=?"); p.append(target)
        if other:
            where.append("other LIKE ?"); p.append(f"%{other}%")
        if q:
            where.append("(other LIKE ? OR target LIKE ? OR cell_first LIKE ? OR imei LIKE ? OR address LIKE ?)"); p += [f"%{q}%"] * 5
        if direction:
            where.append("direction=?"); p.append(direction)
        if service:
            where.append("service=?"); p.append(service)
        if cell:
            where.append("cell_first=?"); p.append(cell)
        if imei:
            where.append("imei=?"); p.append(imei)
        if night:
            where.append("(CAST(substr(ts,12,2) AS INT)>=22 OR CAST(substr(ts,12,2) AS INT)<6)")
        if tod and "," in tod:
            a, b = tod.split(",", 1)
            where.append("(substr(ts,12,5)>=? AND substr(ts,12,5)<=?)" if a <= b else "(substr(ts,12,5)>=? OR substr(ts,12,5)<=?)")
            p += [a, b]
    if start:
        where.append(f"{tscol}>=?"); p.append(start.replace("T", " "))
    if end:
        where.append(f"{tscol}<=?"); p.append(end.replace("T", " "))
    if file_id:
        where.append("file_id=?"); p.append(file_id)
    if id_list:
        where.append(f"id IN ({','.join('?' * len(id_list))})"); p += id_list
    w = " AND ".join(where)
    total = db.query_one(f"SELECT COUNT(*) c FROM {table} WHERE {w}", p)["c"]
    rows = db.query(f"SELECT * FROM {table} WHERE {w} ORDER BY {tscol}, id LIMIT ? OFFSET ?", p + [page_size, (page - 1) * page_size])
    for r in rows:
        r["file"] = names.get(r["file_id"])
    return {"total": total, "page": page, "page_size": page_size, "rows": rows}


# ---------------------------------------------------------------------------
# Assistant
# ---------------------------------------------------------------------------
class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    selected: list[str] | None = None


@app.get("/api/cases/{cid}/assistant/starters")
def api_starters(cid: int = Depends(_case)):
    return engine.starter_questions(cid)


@app.post("/api/cases/{cid}/assistant")
def ask(cid: int, body: AskIn, request: Request, user=Depends(auth.current_user)):
    auth.check_case_access(user, cid)
    res = engine.answer(cid, body.question, body.selected)
    db.execute("INSERT INTO chat_messages (case_id, user_id, role, content) VALUES (?,?,?,?)", (cid, user["id"], "user", body.question))
    mid = db.execute("INSERT INTO chat_messages (case_id, user_id, role, content, payload_json) VALUES (?,?,?,?,?)",
                     (cid, user["id"], "assistant", res["answer"], json.dumps(res, default=str)))
    res["message_id"] = mid
    audit.log(request, user, "assistant_query", cid, {"question": body.question, "intent": res["intent"],
                                                      "supported": res["supported"], "evidence": len(res["evidence"])})
    mark_audited(request)
    return res


@app.get("/api/cases/{cid}/chat")
def chat_history(cid: int, user=Depends(auth.current_user), limit: int = 60):
    auth.check_case_access(user, cid)
    rows = db.query("SELECT m.*, u.username FROM chat_messages m LEFT JOIN users u ON u.id=m.user_id WHERE case_id=? "
                    "ORDER BY m.id DESC LIMIT ?", (cid, limit))[::-1]
    for r in rows:
        r["payload"] = json.loads(r.pop("payload_json") or "null")
    return rows


@app.delete("/api/cases/{cid}/chat")
def clear_chat(cid: int, request: Request, user=Depends(auth.require("write"))):
    auth.check_case_access(user, cid)
    db.execute("DELETE FROM chat_messages WHERE case_id=? AND user_id=?", (cid, user["id"]))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Findings (human verification)
# ---------------------------------------------------------------------------
class FindingIn(BaseModel):
    statement: str = Field(min_length=3)
    question: str | None = None
    evidence: list[dict] = []


@app.get("/api/cases/{cid}/findings")
def list_findings(cid: int, user=Depends(auth.current_user)):
    auth.check_case_access(user, cid)
    rows = db.query("SELECT f.*, u.username creator, r.username reviewer FROM findings f LEFT JOIN users u ON u.id=f.created_by "
                    "LEFT JOIN users r ON r.id=f.reviewed_by WHERE case_id=? ORDER BY f.id DESC", (cid,))
    for r in rows:
        r["evidence"] = json.loads(r.pop("evidence_json") or "[]")
    return rows


@app.post("/api/cases/{cid}/findings")
def add_finding(cid: int, body: FindingIn, request: Request, user=Depends(auth.current_user)):
    auth.check_case_access(user, cid)
    keep = ("kind", "id", "file", "file_id", "row", "target", "other", "msisdn", "ts", "public_ip", "public_port", "ref")
    ev = [{k: e.get(k) for k in keep if k in e} for e in body.evidence[:100]]
    fid = db.execute("INSERT INTO findings (case_id, question, statement, evidence_json, created_by) VALUES (?,?,?,?,?)",
                     (cid, body.question, body.statement, json.dumps(ev), user["id"]))
    audit.log(request, user, "finding_create", cid, {"id": fid, "statement": body.statement[:300]})
    mark_audited(request)
    return {"id": fid}


class ReviewIn(BaseModel):
    status: str
    note: str = ""


@app.patch("/api/cases/{cid}/findings/{fid}")
def review_finding(cid: int, fid: int, body: ReviewIn, request: Request, user=Depends(auth.require("verify"))):
    auth.check_case_access(user, cid)
    if body.status not in ("verified", "rejected", "pending"):
        raise HTTPException(400, "status must be verified, rejected or pending")
    if body.status != "pending" and not body.note.strip():
        raise HTTPException(400, "A review note is required (e.g. which source rows were checked)")
    db.execute("UPDATE findings SET status=?, review_note=?, reviewed_by=?, reviewed_at=datetime('now') WHERE id=? AND case_id=?",
               (body.status, body.note, user["id"], fid, cid))
    audit.log(request, user, f"finding_{body.status}", cid, {"id": fid, "note": body.note})
    mark_audited(request)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Reports & audit
# ---------------------------------------------------------------------------
@app.get("/api/cases/{cid}/report.pdf")
def report_pdf(cid: int, request: Request, user=Depends(auth.require("report"))):
    case = auth.check_case_access(user, cid)
    data = reports.build_pdf(cid, user)
    audit.log(request, user, "report_pdf", cid)
    mark_audited(request)
    fn = re.sub(r"[^A-Za-z0-9_-]+", "_", case["name"])[:60]
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{fn}_report.pdf"'})


@app.get("/api/cases/{cid}/report.xlsx")
def report_xlsx(cid: int, request: Request, user=Depends(auth.require("report"))):
    case = auth.check_case_access(user, cid)
    data = reports.build_xlsx(cid, user)
    audit.log(request, user, "report_xlsx", cid)
    mark_audited(request)
    fn = re.sub(r"[^A-Za-z0-9_-]+", "_", case["name"])[:60]
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{fn}_report.xlsx"'})


@app.get("/api/audit")
def audit_list(user=Depends(auth.require("view_audit")), case_id: int | None = None, username: str | None = None,
               action: str | None = None, limit: int = 300):
    where, p = ["1=1"], []
    if case_id:
        where.append("case_id=?"); p.append(case_id)
    if username:
        where.append("username=?"); p.append(username)
    if action:
        where.append("action LIKE ?"); p.append(f"%{action}%")
    return db.query(f"SELECT * FROM audit_log WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?", p + [min(limit, 2000)])


@app.post("/api/demo/load")
def load_demo(request: Request, user=Depends(auth.require("write"))):
    from .seed import create_demo_case
    cid = create_demo_case(user["id"])
    audit.log(request, user, "demo_case_load", cid)
    mark_audited(request)
    return {"id": cid}


# ---------------------------------------------------------------------------
# Frontend (built SPA)
# ---------------------------------------------------------------------------
@app.get("/{full_path:path}", include_in_schema=False)
def spa(full_path: str):
    if full_path.startswith("api/"):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    dist = os.path.abspath(FRONTEND_DIST)
    target = os.path.abspath(os.path.join(dist, full_path))
    if full_path and target.startswith(dist) and os.path.isfile(target):
        return FileResponse(target)
    index = os.path.join(dist, "index.html")
    if os.path.exists(index):
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
    return JSONResponse({"detail": "Frontend not built. Run `npm run build` in frontend/."}, status_code=404)
