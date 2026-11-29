"""FastAPI application: REST API + static frontend."""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import analysis as A
from . import audit, auth, db, filetype, importer, mapping, normalize, reports, settings
from .assistant import engine, llm

settings.load_dotenv()  # optional .env in the project root (MAPTILER_KEY, CDR_LLM_* ...)


@asynccontextmanager
async def lifespan(_app):
    db.init_db()
    importer.backfill_locations()
    from .seed import ensure_default_users
    ensure_default_users()
    yield


app = FastAPI(title="CDR / IPDR Analysis Tool with AI Investigation Assistant", version="1.0.0", lifespan=lifespan)
MAX_UPLOAD_MB = int(os.environ.get("CDR_MAX_UPLOAD_MB", "50"))
FRONTEND_DIST = os.environ.get("CDR_FRONTEND_DIST", os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "dist"))


# ---------------------------------------------------------------------------
# Middleware: security headers + activity audit for API calls
# ---------------------------------------------------------------------------
SKIP_AUDIT = re.compile(r"^/api/(auth/me|audit|health)")


# Same-origin scripts/API only; map tiles from OpenStreetMap; inline styles are needed by Leaflet/Chart.js.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob: https://tile.openstreetmap.org https://*.tile.openstreetmap.org https://*.basemaps.cartocdn.com https://server.arcgisonline.com https://api.maptiler.com; connect-src 'self'; "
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
            "(SELECT COUNT(*) FROM suspects s WHERE s.case_id=c.id) suspects, "
            "(SELECT COUNT(*) FROM tdump WHERE tdump.case_id=c.id) tdump_records, "
            "(SELECT COUNT(DISTINCT target) FROM cdr WHERE cdr.case_id=c.id) targets, "
            "(SELECT COUNT(*) FROM findings fi WHERE fi.case_id=c.id AND fi.status='pending') pending_findings, "
            "COALESCE((SELECT MAX(uploaded_at) FROM files f WHERE f.case_id=c.id), c.created_at) last_activity "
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


class CaseUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2)
    fir_no: str | None = None
    description: str | None = None
    incident_start: str | None = None
    incident_end: str | None = None


@app.patch("/api/cases/{cid}")
def update_case(cid: int, body: CaseUpdate, request: Request, user=Depends(auth.require("write"))):
    auth.check_case_access(user, cid)
    changes = body.model_dump(exclude_unset=True)
    for k in ("incident_start", "incident_end"):
        if changes.get(k):
            v = changes[k].replace("T", " ")
            changes[k] = v + ":00" if len(v) == 16 else v
        elif k in changes:
            changes[k] = None
    if changes:
        db.execute(f"UPDATE cases SET {', '.join(f'{k}=?' for k in changes)} WHERE id=?", (*changes.values(), cid))
        audit.log(request, user, "case_update", cid, {"fields": list(changes)})
        mark_audited(request)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Settings (map provider) & app configuration
# ---------------------------------------------------------------------------
@app.get("/api/config")
def app_config(user=Depends(auth.current_user)):
    """Configuration the browser needs. The MapTiler key is a browser key (it is sent with every map tile
    request anyway) - restrict it to your own address in the MapTiler dashboard."""
    m = settings.map_config()
    return {"map": {k: m[k] for k in ("provider", "maptiler_key", "style", "styles")},
            "assistant": {"llm_enabled": llm.enabled(), "llm_model": llm.model_name() if llm.enabled() else None}}


@app.get("/api/settings")
def get_settings(user=Depends(auth.require("manage_users"))):
    m = settings.map_config()
    return {"maptiler_key_masked": settings.mask(m["maptiler_key"]), "maptiler_key_source": m["source"],
            "style": m["style"], "styles": m["styles"], "env_locked": m["source"] == "environment / .env",
            "llm_enabled": llm.enabled(), "llm_model": llm.model_name() if llm.enabled() else None}


class MapSettingsIn(BaseModel):
    maptiler_key: str | None = None   # None = keep, "" = remove
    style: str | None = None


@app.put("/api/settings/map")
def put_map_settings(body: MapSettingsIn, request: Request, user=Depends(auth.require("manage_users"))):
    ch = {}
    if body.maptiler_key is not None:
        k = body.maptiler_key.strip()
        if k and not settings.KEY_RE.match(k):
            raise HTTPException(400, "That does not look like a MapTiler API key (letters and digits only).")
        settings.put("maptiler_key", k, user["username"])
        ch["maptiler_key"] = settings.mask(k) if k else "removed"
    if body.style is not None:
        if body.style not in settings.MAP_STYLES:
            raise HTTPException(400, "Unknown map style")
        settings.put("maptiler_style", body.style, user["username"])
        ch["style"] = body.style
    if ch:
        audit.log(request, user, "settings_update", None, ch)
        mark_audited(request)
    return get_settings(user)


def _llm_view() -> dict:
    c = llm.config()
    return {"provider": c["provider"], "url": c["url"], "model": c["model"], "key_masked": settings.mask(c["key"]),
            "source": c["source"], "env_locked": c["source"] == "environment / .env", "enabled": llm.enabled(),
            "providers": settings.LLM_PROVIDERS}


@app.get("/api/settings/llm")
def get_llm_settings(user=Depends(auth.require("manage_users"))):
    return _llm_view()


class LlmSettingsIn(BaseModel):
    provider: str
    model: str | None = None
    url: str | None = None
    key: str | None = None      # None = keep the saved key, "" = remove


def _llm_cfg_from(body: LlmSettingsIn) -> dict:
    if body.provider not in settings.LLM_PROVIDERS:
        raise HTTPException(400, "Unknown AI provider")
    preset = settings.LLM_PROVIDERS[body.provider]
    url = (body.url or "").strip() if body.provider == "custom" else preset["url"]
    if body.provider == "custom" and not re.match(r"^https?://", url):
        raise HTTPException(400, "Enter the full chat-completions address, e.g. https://example.com/v1/chat/completions")
    model = (body.model or "").strip() or preset["model"]
    if body.provider != "off" and not re.fullmatch(r"[A-Za-z0-9_.:/@+-]{1,120}", model or ""):
        raise HTTPException(400, "Enter a model name, e.g. gemini-3.8-flash")
    key = body.key.strip() if body.key is not None else None
    if key and not settings.LLM_KEY_RE.match(key):
        raise HTTPException(400, "That does not look like an API key")
    if key is None:  # keep the saved key (only if it belongs to the same provider)
        key = settings.get("llm_key") if settings.get("llm_provider") == body.provider else None
    return {"provider": body.provider, "url": url, "model": model, "key": key or None}


@app.put("/api/settings/llm")
def put_llm_settings(body: LlmSettingsIn, request: Request, user=Depends(auth.require("manage_users"))):
    if llm.config()["source"] == "environment / .env":
        raise HTTPException(409, "The AI model is set in the .env file / environment (CDR_LLM_* or GEMINI_API_KEY). Change it there.")
    c = _llm_cfg_from(body)
    if c["provider"] not in ("off", "ollama", "custom") and not c["key"]:
        raise HTTPException(400, "Paste the API key for this provider")
    for k in ("provider", "url", "model", "key"):
        settings.put(f"llm_{k}", c[k] if c["provider"] != "off" or k == "provider" else "", user["username"])
    audit.log(request, user, "settings_update", None, {"ai_provider": c["provider"], "ai_model": c["model"],
                                                       "ai_key": settings.mask(c["key"]) if c["key"] else None})
    mark_audited(request)
    return _llm_view()


@app.post("/api/settings/llm/test")
def test_llm_settings(body: LlmSettingsIn, user=Depends(auth.require("manage_users"))):
    """Send one sample question (no case data) to the chosen model and show what it understood."""
    c = _llm_cfg_from(body) if not llm.config()["source"] == "environment / .env" else llm.config()
    if c["provider"] == "off":
        return {"ok": True, "message": "AI model is off – the built-in offline parser answers all questions."}
    q = "S1 ne raat ko sabse zyada kisse baat ki 14 march ko?"
    t0 = time.time()
    try:
        out = llm.route_with(c, q, [{"label": "S1", "name": "Test", "number": "9000000001"}])
    except RuntimeError as e:
        return {"ok": False, "message": str(e)}
    secs = round(time.time() - t0, 1)
    if not out:
        return {"ok": False, "message": f"The model answered in {secs} s but not with the expected JSON – try another model."}
    return {"ok": True, "message": f"✓ {c['model']} answered in {secs} s.", "question": q, "understood": out}


@app.post("/api/settings/llm/models")
def llm_models(body: LlmSettingsIn, user=Depends(auth.require("manage_users"))):
    c = _llm_cfg_from(body) if not llm.config()["source"] == "environment / .env" else llm.config()
    if c["provider"] == "off":
        return {"models": []}
    try:
        return {"models": llm.list_models(c)}
    except RuntimeError as e:
        raise HTTPException(400, f"Could not load the model list: {e}")


@app.get("/api/dashboard")
def dashboard(user=Depends(auth.current_user)):
    if user["role"] == "admin":
        ids = [r["id"] for r in db.query("SELECT id FROM cases")]
    else:
        ids = [r["case_id"] for r in db.query("SELECT case_id FROM case_members WHERE user_id=?", (user["id"],))]
    if not ids:
        return {"totals": {"cases": 0, "files": 0, "cdr": 0, "ipdr": 0, "tdump": 0, "towers": 0, "targets": 0,
                           "pending": 0, "verified": 0}, "activity": [], "pending": []}
    ph = ",".join("?" * len(ids))
    t = db.query_one(
        f"SELECT (SELECT COUNT(*) FROM files WHERE case_id IN ({ph})) files, (SELECT COUNT(*) FROM cdr WHERE case_id IN ({ph})) cdr, "
        f"(SELECT COUNT(*) FROM ipdr WHERE case_id IN ({ph})) ipdr, (SELECT COUNT(*) FROM tdump WHERE case_id IN ({ph})) tdump, "
        f"(SELECT COUNT(*) FROM towers WHERE case_id IN ({ph})) towers, "
        f"(SELECT COUNT(*) FROM (SELECT DISTINCT case_id, target FROM cdr WHERE case_id IN ({ph}))) targets, "
        f"(SELECT COUNT(*) FROM findings WHERE status='pending' AND case_id IN ({ph})) pending, "
        f"(SELECT COUNT(*) FROM findings WHERE status='verified' AND case_id IN ({ph})) verified", ids * 8)
    t["cases"] = len(ids)
    names = {r["id"]: r["name"] for r in db.query(f"SELECT id, name FROM cases WHERE id IN ({ph})", ids)}
    labels = {"login": "signed in", "case_create": "created the case", "file_import": "imported a file", "case_update": "updated the case",
              "assistant_query": "asked the assistant", "finding_create": "raised a finding", "finding_review": "reviewed a finding",
              "report_pdf": "downloaded the PDF report", "report_xlsx": "downloaded the Excel report",
              "demo_case_load": "loaded the demo case", "file_delete": "deleted a file", "finding_verified": "verified a finding",
              "finding_rejected": "rejected a finding", "suspect_add": "added a suspect", "archive_upload": "uploaded a ZIP archive", "settings_update": "changed the settings"}
    act = db.query(f"SELECT ts, username, action, case_id, details FROM audit_log WHERE case_id IN ({ph}) AND action IN "
                   f"({','.join('?' * len(labels))}) ORDER BY id DESC LIMIT 12", (*ids, *labels))
    for a in act:
        a["case_name"] = names.get(a["case_id"])
        a["text"] = labels.get(a["action"], a["action"])
        try:
            d = json.loads(a.pop("details") or "{}")
        except Exception:
            d = {}
        a["detail"] = d.get("filename") or d.get("question") or d.get("name") or ""
    pend = db.query(f"SELECT id, case_id, statement, created_at FROM findings WHERE status='pending' AND case_id IN ({ph}) "
                    "ORDER BY id DESC LIMIT 6", ids)
    for f in pend:
        f["case_name"] = names.get(f["case_id"])
    return {"totals": t, "activity": act, "pending": pend}


@app.get("/api/cases/{cid}")
def get_case(cid: int, user=Depends(auth.current_user)):
    case = auth.check_case_access(user, cid)
    case["members"] = db.query("SELECT u.id, u.username, u.full_name, u.role FROM case_members m JOIN users u ON u.id=m.user_id WHERE m.case_id=?", (cid,))
    case["suspects"] = db.query("SELECT * FROM suspects WHERE case_id=? ORDER BY label", (cid,))
    case["counts"] = db.query_one(
        "SELECT (SELECT COUNT(*) FROM files WHERE case_id=?) files, (SELECT COUNT(*) FROM cdr WHERE case_id=?) cdr, "
        "(SELECT COUNT(*) FROM ipdr WHERE case_id=?) ipdr, (SELECT COUNT(*) FROM tdump WHERE case_id=?) tdump, "
        "(SELECT COUNT(*) FROM towers WHERE case_id=?) towers, "
        "(SELECT COUNT(*) FROM findings WHERE case_id=? AND status='pending') pending", (cid,) * 6)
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


class SuspectUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=20)
    name: str | None = None


@app.patch("/api/cases/{cid}/suspects/{sid}")
def edit_suspect(cid: int, sid: int, body: SuspectUpdate, request: Request, user=Depends(auth.require("write"))):
    auth.check_case_access(user, cid)
    ch = {k: v.strip() for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    if ch:
        try:
            db.execute(f"UPDATE suspects SET {', '.join(f'{k}=?' for k in ch)} WHERE id=? AND case_id=?", (*ch.values(), sid, cid))
        except Exception:
            raise HTTPException(400, "Another suspect already uses this label")
        audit.log(request, user, "suspect_update", cid, {"id": sid, **ch})
        mark_audited(request)
    return {"ok": True}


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


def _pending_dir(cid: int) -> str:
    folder = os.path.join(db.UPLOAD_DIR, str(cid), "pending")
    os.makedirs(folder, exist_ok=True)
    return folder


def _finalise(path: str) -> tuple[str, str]:
    """Detect the real format from the content (extension is ignored), unpack .gz, and rename the stored file to
    <token>.<real ext>. Unsupported files are deleted and reported with a plain-language reason."""
    try:
        fmt = filetype.sniff(path)
        if fmt == "gzip":
            filetype.unwrap_gzip(path, MAX_UPLOAD_MB << 22)
            fmt = filetype.sniff(path)
            if fmt == "gzip":
                raise filetype.UnsupportedFile("The file is compressed twice – please unpack it first.")
    except (filetype.UnsupportedFile, OSError, EOFError) as e:
        if os.path.exists(path):
            os.remove(path)
        raise HTTPException(400, str(e) if isinstance(e, filetype.UnsupportedFile) else f"Could not read file: {e}")
    new = os.path.splitext(path)[0] + "." + filetype.EXT[fmt]
    os.replace(path, new)
    os.chmod(new, 0o600)
    return new, fmt


def _store_bytes(cid: int, data: bytes) -> tuple[str, str, str]:
    path = os.path.join(_pending_dir(cid), secrets.token_urlsafe(18) + ".bin")
    with open(path, "wb") as f:
        f.write(data)
    path, fmt = _finalise(path)
    return os.path.basename(path), path, fmt


async def _save_upload(cid: int, file: UploadFile) -> tuple[str, str, int, str]:
    """Save an upload of any extension; returns (token, path, size, detected format)."""
    path = os.path.join(_pending_dir(cid), secrets.token_urlsafe(18) + ".bin")
    size = 0
    with open(path, "wb") as f:
        while chunk := await file.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD_MB << 20:
                f.close()
                os.remove(path)
                raise HTTPException(413, f"File larger than {MAX_UPLOAD_MB} MB")
            f.write(chunk)
    path, fmt = _finalise(path)
    return os.path.basename(path), path, size, fmt


def _display_name(filename: str | None) -> str:
    name = os.path.basename(filename or "upload")
    return name[:-3] if name.lower().endswith(".gz") and len(name) > 3 else name


def _preview_or_400(path: str, filename: str | None = None) -> dict:
    try:
        return importer.preview(path, filename=filename)
    except Exception as e:
        os.remove(path)
        raise HTTPException(400, f"Could not read file: {e}")


@app.post("/api/cases/{cid}/upload")
async def upload(cid: int, request: Request, file: UploadFile = File(...), user=Depends(auth.require("write"))):
    auth.check_case_access(user, cid)
    token, path, size, fmt = await _save_upload(cid, file)
    filename = _display_name(file.filename)
    if fmt == "zip":
        try:
            members = filetype.zip_members(path, MAX_UPLOAD_MB << 20)
        except filetype.UnsupportedFile as e:
            raise HTTPException(400, str(e))
        finally:
            os.remove(path)
        if len(members) != 1:
            raise HTTPException(400, f"The ZIP contains {len(members)} files – use the drop area on the Import page "
                                     "(it imports every file in a ZIP), or unzip it first.")
        filename, data = members[0]
        token, path, fmt = _store_bytes(cid, data)
    prev = _preview_or_400(path, filename)
    audit.log(request, user, "file_upload", cid, {"filename": filename, "bytes": size, "format": fmt})
    mark_audited(request)
    return {"token": token, "filename": filename, **prev}


def _label_targets(cid: int, rep: dict) -> list[dict]:
    """Add newly seen CDR target numbers as suspects S1, S2... (name taken from the file header when present)."""
    if rep.get("kind") == "ipdr":
        # an IPDR requested for a mobile number: that number is a target (IPDRs of a public IP list many users - skip)
        info = rep.get("file_info") or {}
        num = normalize.norm_number(info.get("input_value"))[0] if info.get("input_type") == "MSISDN" else None
        if not num or num not in {x.get("msisdn") for x in rep.get("subscribers") or []}:
            return []
        rep = {**rep, "targets": [num]}
    elif rep.get("kind") != "cdr" or not rep.get("targets"):
        return []
    existing = db.query("SELECT label, number FROM suspects WHERE case_id=?", (cid,))
    have = {s["number"] for s in existing}
    used = {s["label"] for s in existing}
    info = rep.get("file_info") or {}
    fields = info.get("fields") or {}
    sub_name = next((v for k, v in fields.items() if k.lower().startswith(("subscriber name", "customer name", "name of subscriber"))), "")
    in_num = normalize.norm_number(info.get("input_value"))[0] if info.get("input_type") == "MSISDN" else None
    added = []
    for t in rep["targets"]:
        if t in have:
            continue
        n = 1
        while f"S{n}" in used:
            n += 1
        label = f"S{n}"
        used.add(label)
        name = sub_name if (in_num == t and sub_name and sub_name != "-") else ""
        db.execute("INSERT INTO suspects (case_id, label, name, number) VALUES (?,?,?,?)", (cid, label, name.title()[:80], t))
        added.append({"label": label, "name": name.title()[:80], "number": t})
    return added


def _quick_one(cid: int, request: Request, user: dict, token: str, path: str, filename: str, size: int, fmt: str,
               label_targets: bool) -> dict:
    try:
        prev = importer.preview(path, filename=filename)
    except Exception as e:
        os.remove(path)
        return {"status": "error", "filename": filename, "message": f"Could not read file: {e}"}
    audit.log(request, user, "file_upload", cid, {"filename": filename, "bytes": size, "format": fmt})
    if prev["missing_required"]:
        return {"status": "needs_review", "token": token, "filename": filename, **prev}
    final = os.path.join(db.UPLOAD_DIR, str(cid), token)
    shutil.move(path, final)
    try:
        rep = importer.import_file(cid, final, filename, prev["kind"], prev["mapping"], prev["header_row"], user["id"],
                                   prev["profile"])
    except ValueError as e:
        os.remove(final)
        return {"status": "error", "filename": filename, "message": str(e), "detected": prev["detected"]}
    rep["detected"] = prev["detected"]
    added = _label_targets(cid, rep) if label_targets else []
    audit.log(request, user, "file_import", cid, {"filename": filename, "kind": prev["kind"], "imported": rep["rows_imported"],
                                                  "rejected": rep["rows_rejected"], "sha256": rep["sha256"], "mode": "quick"})
    return {"status": "imported", "filename": filename, "report": rep, "new_suspects": added, "detected": prev["detected"]}


@app.post("/api/cases/{cid}/quick-import")
async def quick_import(cid: int, request: Request, file: UploadFile = File(...), label_targets: bool = True,
                       user=Depends(auth.require("write"))):
    """One step: upload, auto-detect format (from content) + record type + mapping, validate and import.
    Files whose required columns could not be recognised are kept pending and returned for review ('needs_review').
    A ZIP archive returns {status: 'archive', results: [...one result per file inside...]}."""
    auth.check_case_access(user, cid)
    token, path, size, fmt = await _save_upload(cid, file)
    filename = _display_name(file.filename)
    try:
        if fmt != "zip":
            return _quick_one(cid, request, user, token, path, filename, size, fmt, label_targets)
        try:
            members = filetype.zip_members(path, MAX_UPLOAD_MB << 20)
        except filetype.UnsupportedFile as e:
            raise HTTPException(400, str(e))
        finally:
            os.remove(path)
        results = []
        for name, data in sorted(members):
            try:
                t, p, f = _store_bytes(cid, data)
                if f == "zip":
                    os.remove(p)
                    raise HTTPException(400, "ZIP inside a ZIP – please unpack it first.")
            except HTTPException as e:
                results.append({"status": "error", "filename": name, "message": e.detail})
                continue
            results.append(_quick_one(cid, request, user, t, p, name, len(data), f, label_targets))
        audit.log(request, user, "archive_upload", cid, {"filename": filename, "files": len(members)})
        return {"status": "archive", "filename": filename, "results": results}
    finally:
        mark_audited(request)


class PreviewIn(BaseModel):
    token: str
    kind: str | None = None
    header_row: int | None = None
    filename: str | None = None


@app.post("/api/cases/{cid}/preview")
def re_preview(cid: int, body: PreviewIn, user=Depends(auth.require("write"))):
    auth.check_case_access(user, cid)
    return importer.preview(_pending_path(cid, body.token), body.kind, body.header_row, body.filename)


class ImportIn(BaseModel):
    token: str
    filename: str
    kind: str
    mapping: dict[str, str]
    header_row: int
    profile: str | None = None
    target_number: str | None = None
    save_profile_as: str | None = None
    label_targets: bool = False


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
    if body.label_targets:
        rep["new_suspects"] = _label_targets(cid, rep)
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


@app.get("/api/cases/{cid}/locations")
def api_locations(cid: int = Depends(_case), targets: str | None = None, start: str | None = None, end: str | None = None):
    return A.location_all(cid, _list(targets), start, end)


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


@app.get("/api/cases/{cid}/ipdr/cells")
def api_ipdr_cells(cid: int = Depends(_case), msisdn: str = Query(...), start: str | None = None, end: str | None = None):
    return A.ipdr_cells(cid, msisdn, start, end)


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
