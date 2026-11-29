"""SQLite storage layer (stdlib only)."""
from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager

DATA_DIR = os.environ.get("CDR_DATA_DIR", os.path.join(os.path.dirname(__file__), "..", "data"))
DB_PATH = os.environ.get("CDR_DB_PATH", os.path.join(DATA_DIR, "cdr_ipdr.sqlite3"))
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")

_lock = threading.RLock()

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    full_name TEXT,
    role TEXT NOT NULL CHECK (role IN ('admin','investigator','analyst')),
    pw_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    failed_logins INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    fir_no TEXT,
    description TEXT,
    incident_start TEXT,
    incident_end TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS case_members (
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (case_id, user_id)
);

CREATE TABLE IF NOT EXISTS suspects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    name TEXT,
    number TEXT NOT NULL,
    notes TEXT,
    UNIQUE (case_id, number)
);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    stored_path TEXT,
    kind TEXT NOT NULL CHECK (kind IN ('cdr','ipdr','tower','towerdump')),
    profile TEXT,
    mapping_json TEXT,
    header_row INTEGER,
    rows_total INTEGER DEFAULT 0,
    rows_imported INTEGER DEFAULT 0,
    rows_rejected INTEGER DEFAULT 0,
    report_json TEXT,
    sha256 TEXT,
    target_number TEXT,
    uploaded_by INTEGER REFERENCES users(id),
    uploaded_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS cdr (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    row_no INTEGER NOT NULL,
    target TEXT NOT NULL,
    other TEXT NOT NULL,
    other_valid INTEGER NOT NULL DEFAULT 1,
    direction TEXT,
    service TEXT,
    ts TEXT NOT NULL,
    duration INTEGER,
    cell_first TEXT,
    cell_last TEXT,
    imei TEXT,
    imsi TEXT,
    roaming TEXT,
    lat REAL,
    lon REAL,
    address TEXT,
    loc_approx INTEGER NOT NULL DEFAULT 0,  -- 0 exact (cell-site list), 1 locality, 2 PIN-code area
    loc_note TEXT
);
CREATE INDEX IF NOT EXISTS ix_cdr_case_target_ts ON cdr(case_id, target, ts);
CREATE INDEX IF NOT EXISTS ix_cdr_case_other ON cdr(case_id, other);
CREATE INDEX IF NOT EXISTS ix_cdr_file ON cdr(file_id);

-- Tower dump: every subscriber (A party) seen on a cell/site during a time window.
CREATE TABLE IF NOT EXISTS tdump (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    row_no INTEGER NOT NULL,
    a_party TEXT NOT NULL,
    b_party TEXT,
    b_valid INTEGER NOT NULL DEFAULT 0,
    direction TEXT,
    service TEXT,
    ts TEXT NOT NULL,
    duration INTEGER,
    cell_id TEXT,
    imei TEXT,
    imsi TEXT,
    roaming TEXT,
    address TEXT
);
CREATE INDEX IF NOT EXISTS ix_tdump_case_a ON tdump(case_id, a_party, ts);
CREATE INDEX IF NOT EXISTS ix_tdump_case_b ON tdump(case_id, b_party);
CREATE INDEX IF NOT EXISTS ix_tdump_file ON tdump(file_id);

CREATE TABLE IF NOT EXISTS ipdr (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    row_no INTEGER NOT NULL,
    msisdn TEXT,
    imsi TEXT,
    imei TEXT,
    private_ip TEXT,
    public_ip TEXT,
    public_port INTEGER,
    dest_ip TEXT,
    dest_port INTEGER,
    start_ts TEXT,
    end_ts TEXT,
    bytes_up INTEGER,
    bytes_down INTEGER,
    cell_id TEXT,
    apn TEXT,
    service TEXT,
    public_ip6 TEXT,
    ip6_prefix TEXT,
    session_id TEXT,
    session_start TEXT,
    lat REAL,
    lon REAL,
    rat TEXT
);
CREATE INDEX IF NOT EXISTS ix_ipdr_case_pub ON ipdr(case_id, public_ip, start_ts);
CREATE INDEX IF NOT EXISTS ix_ipdr_case_ip6 ON ipdr(case_id, ip6_prefix);
CREATE INDEX IF NOT EXISTS ix_ipdr_case_msisdn ON ipdr(case_id, msisdn, start_ts);

CREATE TABLE IF NOT EXISTS towers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    file_id INTEGER REFERENCES files(id) ON DELETE CASCADE,
    row_no INTEGER,
    cell_id TEXT NOT NULL,
    lat REAL,
    lon REAL,
    address TEXT,
    azimuth TEXT,
    operator TEXT
);
CREATE INDEX IF NOT EXISTS ix_towers_case_cell ON towers(case_id, cell_id);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_by TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS mapping_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    kind TEXT NOT NULL,
    mapping_json TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    question TEXT,
    statement TEXT NOT NULL,
    evidence_json TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','verified','rejected')),
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    reviewed_by INTEGER REFERENCES users(id),
    reviewed_at TEXT,
    review_note TEXT
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    user_id INTEGER REFERENCES users(id),
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    payload_json TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL DEFAULT (datetime('now')),
    user_id INTEGER,
    username TEXT,
    action TEXT NOT NULL,
    case_id INTEGER,
    details TEXT,
    ip TEXT
);
CREATE INDEX IF NOT EXISTS ix_audit_ts ON audit_log(ts);
"""


def _connect() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


_conn: sqlite3.Connection | None = None


def get_conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = _connect()
    return _conn


def reset_connection():
    """Used by tests to point at a fresh database."""
    global _conn
    if _conn is not None:
        _conn.close()
    _conn = None


@contextmanager
def tx():
    conn = get_conn()
    with _lock:
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def query(sql: str, params=()) -> list[dict]:
    with _lock:
        cur = get_conn().execute(sql, params)
        return [dict(r) for r in cur.fetchall()]


def query_one(sql: str, params=()) -> dict | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params=()) -> int:
    with tx() as conn:
        cur = conn.execute(sql, params)
        return cur.lastrowid


def _migrate(conn: sqlite3.Connection):
    """Upgrade databases created by older versions (keeps all data)."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='files'").fetchone()
    if row and "towerdump" not in row[0]:
        # widen the record-type CHECK constraint (SQLite needs a table rebuild for that)
        conn.commit()
        conn.execute("PRAGMA foreign_keys=OFF")
        try:
            conn.execute("BEGIN")
            new_sql = row[0].replace("CREATE TABLE files", "CREATE TABLE files_new", 1).replace(
                "'cdr','ipdr','tower')", "'cdr','ipdr','tower','towerdump')", 1)
            conn.execute(new_sql)
            conn.execute("INSERT INTO files_new SELECT * FROM files")
            conn.execute("DROP TABLE files")
            conn.execute("ALTER TABLE files_new RENAME TO files")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.execute("PRAGMA foreign_keys=ON")


def _add_columns(conn: sqlite3.Connection):
    """Add columns introduced by newer versions to existing tables."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(cdr)")}
    if cols and "loc_approx" not in cols:
        conn.execute("ALTER TABLE cdr ADD COLUMN loc_approx INTEGER NOT NULL DEFAULT 0")
    if cols and "loc_note" not in cols:
        conn.execute("ALTER TABLE cdr ADD COLUMN loc_note TEXT")
    icols = {r[1] for r in conn.execute("PRAGMA table_info(ipdr)")}
    for col, typ in (("public_ip6", "TEXT"), ("ip6_prefix", "TEXT"), ("session_id", "TEXT"), ("session_start", "TEXT"),
                     ("lat", "REAL"), ("lon", "REAL"), ("rat", "TEXT")):
        if icols and col not in icols:
            conn.execute(f"ALTER TABLE ipdr ADD COLUMN {col} {typ}")
    conn.commit()


def init_db():
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    with _lock:
        _migrate(get_conn())
        _add_columns(get_conn())
    with tx() as conn:
        conn.executescript(SCHEMA)
