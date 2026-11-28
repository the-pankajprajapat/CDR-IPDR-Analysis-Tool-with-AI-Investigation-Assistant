"""Default users and the synthetic demo case."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

from . import auth, db, importer

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SAMPLE_DIR = os.environ.get("CDR_SAMPLE_DIR", os.path.join(ROOT, "sample_data"))

DEFAULT_USERS = [
    ("admin", os.environ.get("CDR_ADMIN_PASSWORD", "Admin@123"), "admin", "System Administrator"),
    ("io.sharma", os.environ.get("CDR_IO_PASSWORD", "Investigator@123"), "investigator", "SI Anil Sharma (Investigating Officer)"),
    ("analyst", os.environ.get("CDR_ANALYST_PASSWORD", "Analyst@123"), "analyst", "Cyber Cell Analyst (read-only)"),
]

DEMO_FILES = [
    ("cell_towers.csv", None),
    ("cdr_operatorA_airtel_style_S1.csv", None),
    ("cdr_operatorB_jio_style_S2.csv", None),
    ("cdr_operatorC_vi_style_S3.xlsx", None),
    ("ipdr_operatorB_sessions.csv", None),
    ("tower_dump_johari_bazaar_operatorA.csv", "towerdump"),
    ("tower_dump_kishangarh_operatorA.csv", "towerdump"),
]
DEMO_SUSPECTS = [("S1", "Ravi Meena", "9829012345"), ("S2", "Imran Khan", "9928011223"), ("S3", "Deepak Saini", "7014455667")]


def ensure_default_users():
    if db.query_one("SELECT 1 x FROM users LIMIT 1"):
        return
    for u, p, r, n in DEFAULT_USERS:
        auth.create_user(u, p, r, n)


def ensure_sample_data():
    if all(os.path.exists(os.path.join(SAMPLE_DIR, f)) for f, _ in DEMO_FILES):
        return
    script = os.path.join(ROOT, "backend", "scripts", "generate_sample_data.py")
    subprocess.check_call([sys.executable, script, SAMPLE_DIR])


def create_demo_case(user_id: int | None) -> int:
    ensure_sample_data()
    cid = db.execute(
        "INSERT INTO cases (name, fir_no, description, incident_start, incident_end, created_by) VALUES (?,?,?,?,?,?)",
        ("Demo: Johari Bazaar jewellery robbery (synthetic)", "FIR 112/2026",
         "Synthetic demo case. Robbery at a jewellery shop in Johari Bazaar, Jaipur on 14-03-2026 ~23:30. "
         "Extortion e-mail on 15-03-2026 10:12:33 from public IP 49.36.128.77, source port 40123.",
         "2026-03-14 23:00:00", "2026-03-15 00:30:00", user_id))
    for u in db.query("SELECT id FROM users"):
        db.execute("INSERT OR IGNORE INTO case_members (case_id, user_id) VALUES (?,?)", (cid, u["id"]))
    for label, name, num in DEMO_SUSPECTS:
        db.execute("INSERT INTO suspects (case_id, label, name, number) VALUES (?,?,?,?)", (cid, label, name, num))
    folder = os.path.join(db.UPLOAD_DIR, str(cid))
    os.makedirs(folder, exist_ok=True)
    for fname, kind in DEMO_FILES:
        dst = os.path.join(folder, f"demo_{fname}")
        shutil.copy(os.path.join(SAMPLE_DIR, fname), dst)
        prev = importer.preview(dst, kind)
        importer.import_file(cid, dst, fname, prev["kind"], prev["mapping"], prev["header_row"], user_id, prev["profile"])
    return cid


if __name__ == "__main__":
    db.init_db()
    ensure_default_users()
    admin = db.query_one("SELECT id FROM users WHERE username='admin'")
    print("Demo case id:", create_demo_case(admin["id"] if admin else None))
