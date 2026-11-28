"""Query / activity audit log."""
from __future__ import annotations

import json

from fastapi import Request

from . import db


def log(request: Request | None, user: dict | None, action: str, case_id: int | None = None, details=None):
    ip = None
    if request is not None:
        ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else None)
    if details is not None and not isinstance(details, str):
        details = json.dumps(details, ensure_ascii=False, default=str)[:4000]
    db.execute(
        "INSERT INTO audit_log (user_id, username, action, case_id, details, ip) VALUES (?,?,?,?,?,?)",
        (user["id"] if user else None, user["username"] if user else None, action, case_id, details, ip),
    )
