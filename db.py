"""
SQLite3 database layer for the Smart Queue Management System.

Design notes:
- A single file, smart_queue.db, holds all application data (no MySQL/Firebase).
- WAL mode is enabled for better concurrent read/write behavior under
  simultaneous queue operations (Call Next / Mark Serving / Complete, etc).
- Token numbers are generated inside a single transaction using an
  UPDATE ... RETURNING-style counter row (token_counters), which avoids the
  classic "SELECT MAX(...) then INSERT" race condition between two staff
  members calling 'Register' for the same department at the same moment.
- Staff accounts are department-scoped (staff.department_id). A staff
  member can only ever authenticate into, and only ever queries data
  scoped to, their own department_id — enforced in utils/auth.py and every
  route in routes_staff.py, never trusted from the URL or a form field.
"""
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime

from config import Config

_local = threading.local()


def get_connection():
    """Return a thread-local SQLite connection (Flask dev server is
    multi-threaded by default, so each thread gets its own connection)."""
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(
            Config.DATABASE_PATH,
            detect_types=sqlite3.PARSE_DECLTYPES,
            timeout=15,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 15000")
        _local.conn = conn
    return conn


@contextmanager
def tx():
    """Context manager giving a connection inside an explicit transaction.
    Commits on success, rolls back on any exception."""
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


SCHEMA = """
CREATE TABLE IF NOT EXISTS departments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    department_name TEXT NOT NULL,
    department_code TEXT NOT NULL UNIQUE,
    token_prefix TEXT NOT NULL,
    description TEXT,
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS staff (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    department_id INTEGER NOT NULL REFERENCES departments(id),
    username TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'staff',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(department_id, username)
);

CREATE TABLE IF NOT EXISTS token_counters (
    department_id INTEGER PRIMARY KEY REFERENCES departments(id),
    next_number INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS service_categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    department_id INTEGER NOT NULL REFERENCES departments(id),
    category_name TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    UNIQUE(department_id, category_name)
);

CREATE TABLE IF NOT EXISTS visitors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    visitor_reference TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    mobile TEXT NOT NULL,
    email TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_number TEXT NOT NULL UNIQUE,
    visitor_id INTEGER NOT NULL REFERENCES visitors(id),
    department_id INTEGER NOT NULL REFERENCES departments(id),
    service_category_id INTEGER NOT NULL REFERENCES service_categories(id),
    status TEXT NOT NULL DEFAULT 'WAITING'
        CHECK (status IN ('WAITING','CALLED','SERVING','COMPLETED','NO-SHOW')),
    tracking_code TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    called_at TEXT,
    serving_at TEXT,
    completed_at TEXT,
    estimated_waiting_time INTEGER
);

CREATE TABLE IF NOT EXISTS email_notification_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_id INTEGER REFERENCES tokens(id),
    visitor_id INTEGER REFERENCES visitors(id),
    department_id INTEGER REFERENCES departments(id),
    recipient_email TEXT,
    sender_email TEXT,
    subject TEXT,
    status TEXT NOT NULL,
    error_message TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_email_logs_token ON email_notification_logs(token_id);
CREATE INDEX IF NOT EXISTS idx_email_logs_department ON email_notification_logs(department_id, created_at);

CREATE INDEX IF NOT EXISTS idx_tokens_dept_status ON tokens(department_id, status);
CREATE INDEX IF NOT EXISTS idx_tokens_created ON tokens(created_at);
CREATE INDEX IF NOT EXISTS idx_tokens_dept_created ON tokens(department_id, created_at);

CREATE TABLE IF NOT EXISTS queue_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_id INTEGER NOT NULL REFERENCES tokens(id),
    previous_status TEXT,
    new_status TEXT NOT NULL,
    changed_at TEXT NOT NULL DEFAULT (datetime('now')),
    changed_by TEXT
);

CREATE TABLE IF NOT EXISTS daily_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_date TEXT NOT NULL,
    department_id INTEGER NOT NULL REFERENCES departments(id),
    total_registrations INTEGER NOT NULL DEFAULT 0,
    waiting_count INTEGER NOT NULL DEFAULT 0,
    called_count INTEGER NOT NULL DEFAULT 0,
    serving_count INTEGER NOT NULL DEFAULT 0,
    completed_count INTEGER NOT NULL DEFAULT 0,
    no_show_count INTEGER NOT NULL DEFAULT 0,
    average_waiting_time REAL,
    average_service_time REAL,
    UNIQUE(report_date, department_id)
);

-- One row per department holding the last VALID NOW/NEXT values sourced
-- from the external display API (https://aislyntech.com/Asy/25-update.php).
-- Updated only for the department(s) actually present in a given API
-- response (see utils/external_api.py::sync_department_live) — every other
-- department's row is left untouched, and a row is never overwritten with
-- null/empty values. Persists across restarts since it lives in SQLite3.
CREATE TABLE IF NOT EXISTS department_live_status (
    department_id INTEGER PRIMARY KEY REFERENCES departments(id),
    now_token TEXT,
    next_token TEXT,
    source_name TEXT,
    api_created_at TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    source TEXT NOT NULL DEFAULT 'internal'
);

CREATE TABLE IF NOT EXISTS api_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    department_name TEXT,
    now_token TEXT,
    next_token TEXT,
    created_at TEXT,
    response_status TEXT,
    received_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def init_db():
    conn = get_connection()
    conn.executescript(SCHEMA)
    conn.commit()
    _migrate(conn)
    _seed_departments(conn)
    conn.commit()


def _migrate(conn):
    """Safe, additive migrations for databases created by an earlier version
    of this project. Never drops data; only adds columns/tables that are
    missing. CREATE TABLE IF NOT EXISTS above already handles brand-new
    tables (department_live_status); this handles the one column added to
    a table that pre-existed in older deployments (staff.department_id)."""
    visitor_cols = {row["name"] for row in conn.execute("PRAGMA table_info(visitors)").fetchall()}
    if "email" not in visitor_cols:
        conn.execute("ALTER TABLE visitors ADD COLUMN email TEXT")

    cols = {row["name"] for row in conn.execute("PRAGMA table_info(staff)").fetchall()}
    if "department_id" not in cols:
        # Older builds had a single global staff table with no department
        # scoping. Add the column (nullable) rather than dropping/recreating
        # the table, so any existing accounts are preserved — they simply
        # won't be able to log in under the new per-department portals
        # until an administrator assigns them a department_id directly in
        # the database, or a fresh account is created via /staff/<dept>/setup.
        conn.execute("ALTER TABLE staff ADD COLUMN department_id INTEGER REFERENCES departments(id)")
        conn.commit()


def _seed_departments(conn):
    for dept in Config.DEPARTMENTS:
        row = conn.execute(
            "SELECT id FROM departments WHERE department_code = ?", (dept["code"],)
        ).fetchone()
        if row is None:
            cur = conn.execute(
                "INSERT INTO departments (department_name, department_code, token_prefix, description, is_active) "
                "VALUES (?, ?, ?, ?, 1)",
                (dept["name"], dept["code"], dept["prefix"], dept.get("description", f"{dept['name']} queue")),
            )
            dept_id = cur.lastrowid
            conn.execute(
                "INSERT INTO token_counters (department_id, next_number) VALUES (?, ?)",
                (dept_id, dept["start"]),
            )
        else:
            dept_id = row["id"]
            conn.execute(
                "INSERT OR IGNORE INTO token_counters (department_id, next_number) VALUES (?, ?)",
                (dept_id, dept["start"]),
            )

        conn.execute(
            "INSERT OR IGNORE INTO department_live_status (department_id, source) VALUES (?, 'internal')",
            (dept_id,),
        )

        existing = {
            r["category_name"]
            for r in conn.execute(
                "SELECT category_name FROM service_categories WHERE department_id = ?", (dept_id,)
            ).fetchall()
        }
        for cat in Config.DEFAULT_SERVICE_CATEGORIES.get(dept["code"], []):
            if cat not in existing:
                conn.execute(
                    "INSERT INTO service_categories (department_id, category_name, is_active) VALUES (?, ?, 1)",
                    (dept_id, cat),
                )


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
