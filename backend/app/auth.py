"""Authentication, sessions and role-based access control."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta

from fastapi import Depends, Header, HTTPException, Request

from . import db

SESSION_HOURS = int(os.environ.get("CDR_SESSION_HOURS", "8"))
MAX_FAILED = 5
LOCK_MINUTES = 15
PBKDF2_ROUNDS = 200_000

# Permissions per role. "analyst" is read-only (can analyse + ask the assistant
# but cannot import data, verify findings or manage users).
ROLE_PERMS = {
    "admin": {"read", "write", "verify", "report", "manage_users", "view_audit"},
    "investigator": {"read", "write", "verify", "report"},
    "analyst": {"read", "report"},
}


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${PBKDF2_ROUNDS}${salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, rounds, salt, digest = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(rounds))
        return hmac.compare_digest(dk.hex(), digest)
    except Exception:
        return False


def now_s() -> str:
    return datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")


def create_user(username: str, password: str, role: str, full_name: str = "") -> int:
    if role not in ROLE_PERMS:
        raise ValueError("invalid role")
    return db.execute(
        "INSERT INTO users (username, full_name, role, pw_hash) VALUES (?,?,?,?)",
        (username, full_name, role, hash_password(password)),
    )


def login(username: str, password: str) -> tuple[str, dict]:
    user = db.query_one("SELECT * FROM users WHERE username=?", (username,))
    if not user or not user["active"]:
        raise HTTPException(401, "Invalid username or password")
    if user["locked_until"] and user["locked_until"] > now_s():
        raise HTTPException(423, "Account temporarily locked after repeated failed logins")
    if not verify_password(password, user["pw_hash"]):
        failed = user["failed_logins"] + 1
        locked = (datetime.utcnow() + timedelta(minutes=LOCK_MINUTES)).strftime("%Y-%m-%d %H:%M:%S") if failed >= MAX_FAILED else None
        db.execute("UPDATE users SET failed_logins=?, locked_until=? WHERE id=?", (0 if locked else failed, locked, user["id"]))
        raise HTTPException(401, "Invalid username or password")
    db.execute("UPDATE users SET failed_logins=0, locked_until=NULL WHERE id=?", (user["id"],))
    token = secrets.token_urlsafe(32)
    expires = (datetime.utcnow() + timedelta(hours=SESSION_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
    db.execute("INSERT INTO sessions (token, user_id, expires_at) VALUES (?,?,?)", (_token_key(token), user["id"], expires))
    return token, public_user(user)


def _token_key(token: str) -> str:
    # store only a hash of the bearer token
    return hashlib.sha256(token.encode()).hexdigest()


def logout(token: str):
    db.execute("DELETE FROM sessions WHERE token=?", (_token_key(token),))


def public_user(u: dict) -> dict:
    return {"id": u["id"], "username": u["username"], "full_name": u["full_name"], "role": u["role"],
            "permissions": sorted(ROLE_PERMS[u["role"]])}


def _extract_token(request: Request, authorization: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    # allow ?token= for file downloads opened in a new tab
    return request.query_params.get("token")


def current_user(request: Request, authorization: str | None = Header(default=None)) -> dict:
    token = _extract_token(request, authorization)
    if not token:
        raise HTTPException(401, "Not authenticated")
    row = db.query_one(
        "SELECT u.* , s.expires_at FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=?",
        (_token_key(token),),
    )
    if not row or row["expires_at"] < now_s() or not row["active"]:
        raise HTTPException(401, "Session expired - please sign in again")
    user = public_user(row)
    user["token"] = token
    request.state.user = user
    return user


def require(perm: str):
    def dep(user: dict = Depends(current_user)) -> dict:
        if perm not in ROLE_PERMS[user["role"]]:
            raise HTTPException(403, f"Your role ({user['role']}) is not permitted to perform this action")
        return user
    return dep


def check_case_access(user: dict, case_id: int) -> dict:
    case = db.query_one("SELECT * FROM cases WHERE id=?", (case_id,))
    if not case:
        raise HTTPException(404, "Case not found")
    if user["role"] != "admin":
        member = db.query_one("SELECT 1 FROM case_members WHERE case_id=? AND user_id=?", (case_id, user["id"]))
        if not member:
            raise HTTPException(403, "You are not assigned to this case")
    return case
