"""
Core queue operations: token generation, status transitions, and the
derived numbers (position in queue, estimated wait) used by the visitor
tracking page. Kept separate from Flask routes so it's independently
testable and reusable by both the registration endpoint and any future
API consumer.
"""
import secrets
import string
from datetime import datetime

from db import tx, now_str
from config import Config

VALID_TRANSITIONS = {
    "WAITING": {"CALLED", "NO-SHOW"},
    "CALLED": {"SERVING", "NO-SHOW", "WAITING"},  # WAITING = recall-to-queue edge case
    "SERVING": {"COMPLETED", "NO-SHOW"},
    "COMPLETED": set(),
    "NO-SHOW": {"WAITING"},  # allow re-opening a mistaken no-show
}


def _tracking_code():
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(10))


def _visitor_reference():
    return "V" + "".join(secrets.choice(string.digits) for _ in range(8))


def generate_token(department_id, service_category_id, visitor_name, visitor_mobile, visitor_email=None):
    """Atomically allocate the next token number for a department and create
    the visitor + token rows. Uses an immediate-mode transaction + a
    dedicated counter table so two simultaneous registrations for the same
    department can never receive the same token number."""
    with tx() as conn:
        dept = conn.execute(
            "SELECT * FROM departments WHERE id = ? AND is_active = 1", (department_id,)
        ).fetchone()
        if dept is None:
            raise ValueError("Unknown or inactive department")

        cat = conn.execute(
            "SELECT * FROM service_categories WHERE id = ? AND department_id = ? AND is_active = 1",
            (service_category_id, department_id),
        ).fetchone()
        if cat is None:
            raise ValueError("Unknown or inactive service category for this department")

        counter = conn.execute(
            "SELECT next_number FROM token_counters WHERE department_id = ?", (department_id,)
        ).fetchone()
        next_number = counter["next_number"]
        conn.execute(
            "UPDATE token_counters SET next_number = ? WHERE department_id = ?",
            (next_number + 1, department_id),
        )
        token_number = f"{dept['token_prefix']}-{next_number}"

        visitor_ref = _visitor_reference()
        cur = conn.execute(
            "INSERT INTO visitors (visitor_reference, name, mobile, email) VALUES (?, ?, ?, ?)",
            (visitor_ref, visitor_name.strip(), visitor_mobile.strip(), (visitor_email or "").strip().lower()),
        )
        visitor_id = cur.lastrowid

        tracking_code = _tracking_code()
        est_wait = estimate_wait_minutes(conn, department_id)

        cur = conn.execute(
            "INSERT INTO tokens (token_number, visitor_id, department_id, service_category_id, "
            "status, tracking_code, created_at, estimated_waiting_time) "
            "VALUES (?, ?, ?, ?, 'WAITING', ?, ?, ?)",
            (token_number, visitor_id, department_id, service_category_id,
             tracking_code, now_str(), est_wait),
        )
        token_id = cur.lastrowid
        conn.execute(
            "INSERT INTO queue_history (token_id, previous_status, new_status, changed_at, changed_by) "
            "VALUES (?, NULL, 'WAITING', ?, 'system:registration')",
            (token_id, now_str()),
        )

        return {
            "token_id": token_id,
            "token_number": token_number,
            "tracking_code": tracking_code,
            "visitor_reference": visitor_ref,
            "estimated_waiting_time": est_wait,
        }


def estimate_wait_minutes(conn, department_id):
    """Estimate wait time for a NEW registration: (# ahead in WAITING+CALLED+SERVING)
    * average service time for the department (falls back to a sane default
    when there isn't enough history yet)."""
    ahead = conn.execute(
        "SELECT COUNT(*) c FROM tokens WHERE department_id = ? AND status IN ('WAITING','CALLED','SERVING')",
        (department_id,),
    ).fetchone()["c"]
    avg_service = conn.execute(
        "SELECT AVG((julianday(completed_at) - julianday(serving_at)) * 24 * 60) a "
        "FROM tokens WHERE department_id = ? AND status = 'COMPLETED' AND serving_at IS NOT NULL "
        "AND completed_at IS NOT NULL AND created_at >= datetime('now', '-14 days')",
        (department_id,),
    ).fetchone()["a"]
    minutes_each = avg_service if avg_service and avg_service > 0 else Config.DEFAULT_SERVICE_MINUTES
    return round(max(ahead, 0) * minutes_each)


def change_status(token_id, new_status, changed_by="staff"):
    """Validate and apply a status transition, stamping the relevant
    timestamp column and writing a queue_history row. Raises ValueError on
    an illegal transition so routes can turn that into a 400 response."""
    with tx() as conn:
        token = conn.execute("SELECT * FROM tokens WHERE id = ?", (token_id,)).fetchone()
        if token is None:
            raise ValueError("Token not found")
        current = token["status"]
        if new_status not in VALID_TRANSITIONS.get(current, set()):
            raise ValueError(f"Cannot move token from {current} to {new_status}")

        ts_col = {
            "CALLED": "called_at",
            "SERVING": "serving_at",
            "COMPLETED": "completed_at",
        }.get(new_status)

        if new_status == "WAITING":
            # Recall-to-queue or reopening a no-show: clear downstream timestamps.
            conn.execute(
                "UPDATE tokens SET status='WAITING', called_at=NULL, serving_at=NULL, completed_at=NULL WHERE id = ?",
                (token_id,),
            )
        elif ts_col:
            conn.execute(
                f"UPDATE tokens SET status = ?, {ts_col} = ? WHERE id = ?",
                (new_status, now_str(), token_id),
            )
        else:
            conn.execute("UPDATE tokens SET status = ? WHERE id = ?", (new_status, token_id))

        conn.execute(
            "INSERT INTO queue_history (token_id, previous_status, new_status, changed_at, changed_by) "
            "VALUES (?, ?, ?, ?, ?)",
            (token_id, current, new_status, now_str(), changed_by),
        )
        return conn.execute("SELECT * FROM tokens WHERE id = ?", (token_id,)).fetchone()


def recall_token(token_id, changed_by="staff"):
    """Re-announce an already CALLED token without generating a new one or
    changing its status — just logs the recall event for the audit trail."""
    with tx() as conn:
        token = conn.execute("SELECT * FROM tokens WHERE id = ?", (token_id,)).fetchone()
        if token is None:
            raise ValueError("Token not found")
        if token["status"] not in ("CALLED", "SERVING"):
            raise ValueError("Only a CALLED or SERVING token can be recalled")
        conn.execute(
            "INSERT INTO queue_history (token_id, previous_status, new_status, changed_at, changed_by) "
            "VALUES (?, ?, ?, ?, ?)",
            (token_id, token["status"], f"RECALL:{token['status']}", now_str(), changed_by),
        )
        return token


def call_next_token(department_id, changed_by="staff"):
    """Select the earliest eligible WAITING token for a department (FIFO by
    created_at) and move it to CALLED. Returns None if the queue is empty."""
    with tx() as conn:
        token = conn.execute(
            "SELECT * FROM tokens WHERE department_id = ? AND status = 'WAITING' "
            "ORDER BY created_at ASC, id ASC LIMIT 1",
            (department_id,),
        ).fetchone()
        if token is None:
            return None
        conn.execute(
            "UPDATE tokens SET status = 'CALLED', called_at = ? WHERE id = ?",
            (now_str(), token["id"]),
        )
        conn.execute(
            "INSERT INTO queue_history (token_id, previous_status, new_status, changed_at, changed_by) "
            "VALUES (?, 'WAITING', 'CALLED', ?, ?)",
            (token["id"], now_str(), changed_by),
        )
        return conn.execute("SELECT * FROM tokens WHERE id = ?", (token["id"],)).fetchone()


def get_tracking_info(conn, token_row):
    """Build the full visitor-facing tracking payload for one token."""
    from utils.external_api import get_department_live, refresh_department_internal_fallback

    dept = conn.execute("SELECT * FROM departments WHERE id = ?", (token_row["department_id"],)).fetchone()
    cat = conn.execute("SELECT * FROM service_categories WHERE id = ?", (token_row["service_category_id"],)).fetchone()

    # NOW / NEXT shown to the visitor is the same department-specific value
    # shown on the staff dashboard — API-sourced when available, otherwise
    # kept in step with our own live queue state (see utils/external_api.py).
    refresh_department_internal_fallback(conn, token_row["department_id"])
    live = get_department_live(conn, token_row["department_id"])
    current_token_display = live["now_token"] if live else None
    next_token_display = live["next_token"] if live else None

    ahead = 0
    position = None
    if token_row["status"] == "WAITING":
        ahead = conn.execute(
            "SELECT COUNT(*) c FROM tokens WHERE department_id = ? AND status IN ('WAITING','CALLED','SERVING') "
            "AND created_at < ?",
            (token_row["department_id"], token_row["created_at"]),
        ).fetchone()["c"]
        position = ahead + 1

    return {
        "token_number": token_row["token_number"],
        "status": token_row["status"],
        "department_name": dept["department_name"],
        "department_code": dept["department_code"],
        "service_category": cat["category_name"],
        "current_token": current_token_display,
        "next_token": next_token_display,
        "people_ahead": ahead,
        "queue_position": position,
        "estimated_waiting_time": token_row["estimated_waiting_time"],
        "registered_at": token_row["created_at"],
        "called_at": token_row["called_at"],
        "serving_at": token_row["serving_at"],
        "completed_at": token_row["completed_at"],
    }
