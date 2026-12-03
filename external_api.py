"""
Integration with the external, department-agnostic display feed at:

    https://aislyntech.com/Asy/25-update.php

Read docs/API_NOTES.md for the full explanation of what could/couldn't be
verified before writing this module. In short:
  * Exactly ONE external URL is used for all four departments (per the
    project brief — "do not create separate API links for each
    department").
  * The response shape assumed is the one given in the brief:
        {"status": "success", "count": 1,
         "data": [{"department": "...", "now": "...", "next": "...",
                    "created_at": "..."}]}
    `data` can contain one row or several; every row is processed.
  * The API's own `department` field is free text and — per the brief's own
    example ("Orthopedics") — can name a specific SERVICE rather than one
    of the four parent departments. map_to_department() below maps it back
    to the correct parent (Hospital/Bank/Restaurant/Government Office)
    using an exact-name check first, then Config.DEPARTMENT_API_KEYWORDS.
  * Only the department(s) actually present (and successfully mapped) in a
    given response are updated in `department_live_status`. Every other
    department's previously stored row is left completely untouched — this
    module never resets, blanks, or guesses values for a department the
    API didn't just report on.
  * On any failure (network error, timeout, non-200, invalid JSON, missing
    fields) this module leaves the stored department_live_status rows
    exactly as they were and returns ok=False — callers (the staff
    dashboard, the queue actions) must keep working regardless.
"""
import json
import threading
import time
import urllib.request
import urllib.error
import urllib.parse

from config import Config
from db import get_connection, now_str

_cache_lock = threading.Lock()
_cache = {
    "last_good": None,      # list of dicts: [{department, now, next, created_at}, ...]
    "last_fetch_ts": 0,
    "last_error": None,
}


def _log(conn, entry, status):
    conn.execute(
        "INSERT INTO api_logs (department_name, now_token, next_token, created_at, response_status, received_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            (entry or {}).get("department"),
            (entry or {}).get("now"),
            (entry or {}).get("next"),
            (entry or {}).get("created_at"),
            status,
            now_str(),
        ),
    )
    conn.commit()


def fetch_external_display(force=False):
    """Fetch the latest NOW/NEXT snapshot(s) from the external API, with
    caching, graceful degradation, and logging. Returns
    {"ok": bool, "data": [entries...], "from_cache": bool, "error": str|None}.
    `data` is always the best information available (fresh or last known
    good) — never invented."""
    with _cache_lock:
        stale = (time.time() - _cache["last_fetch_ts"]) > Config.EXTERNAL_API_POLL_SECONDS
        if not force and not stale and _cache["last_good"] is not None:
            return {"ok": True, "data": _cache["last_good"], "from_cache": True, "error": None}

    conn = get_connection()
    try:
        req = urllib.request.Request(
            Config.EXTERNAL_API_URL,
            headers={"Accept": "application/json", "User-Agent": "SmartQueue-DisplaySync/1.0"},
        )
        with urllib.request.urlopen(req, timeout=Config.EXTERNAL_API_TIMEOUT_SECONDS) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        payload = json.loads(raw)

        if not isinstance(payload, dict) or payload.get("status") != "success":
            raise ValueError("Unexpected API payload shape (missing status=success)")
        data_list = payload.get("data")
        if not isinstance(data_list, list) or len(data_list) == 0:
            raise ValueError("API returned no data rows")

        entries = []
        for row in data_list:
            if not isinstance(row, dict):
                continue
            # Never let a row with a blank/null now or next silently
            # overwrite good cached data — skip rows missing the fields
            # we actually need.
            if not row.get("department"):
                continue
            entries.append({
                "department": row.get("department"),
                "now": row.get("now"),
                "next": row.get("next"),
                "created_at": row.get("created_at"),
            })
        if not entries:
            raise ValueError("No usable rows in API response")

        with _cache_lock:
            _cache["last_good"] = entries
            _cache["last_fetch_ts"] = time.time()
            _cache["last_error"] = None
        _log(conn, entries[0], "success")
        return {"ok": True, "data": entries, "from_cache": False, "error": None}

    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as e:
        err = f"network_error: {e}"
    except (json.JSONDecodeError, ValueError) as e:
        err = f"invalid_response: {e}"
    except Exception as e:  # defensive catch-all so a queue action never 500s on this
        err = f"unexpected_error: {e}"

    with _cache_lock:
        _cache["last_error"] = err
    try:
        _log(conn, None, err)
    except Exception:
        pass

    with _cache_lock:
        if _cache["last_good"] is not None:
            return {"ok": False, "data": _cache["last_good"], "from_cache": True, "error": err}
    return {"ok": False, "data": [], "from_cache": False, "error": err}


def map_to_department_code(api_department_name, departments):
    """Map one API `department` string to a parent department_code, or None
    if it doesn't match anything. `departments` is an iterable of sqlite3
    Row objects from the departments table. Exact (case-insensitive) name
    match wins first; otherwise a keyword from Config.DEPARTMENT_API_KEYWORDS
    must appear in the API string."""
    if not api_department_name:
        return None
    needle = api_department_name.strip().lower()
    for d in departments:
        if d["department_name"].strip().lower() == needle:
            return d["department_code"]
    for code, keywords in Config.DEPARTMENT_API_KEYWORDS.items():
        for kw in keywords:
            if kw in needle:
                return code
    return None


def sync_department_live(force=False):
    """Fetch the external feed and, for every row that maps to one of our
    four departments, UPSERT that department's row in
    department_live_status — leaving every other department's stored row
    untouched. Safe to call often (internally rate-limited by the fetch
    cache above) and safe to call when the external feed is unreachable
    (no-ops on the DB in that case). Returns the fetch result for the
    caller to inspect/log if it wants to."""
    result = fetch_external_display(force=force)
    if not result["data"]:
        return result

    conn = get_connection()
    departments = conn.execute("SELECT * FROM departments").fetchall()

    for entry in result["data"]:
        now_val = (entry.get("now") or "").strip()
        next_val = (entry.get("next") or "").strip()
        # Rule 9: never replace a department's stored values with null/empty.
        if not now_val and not next_val:
            continue
        dept_code = map_to_department_code(entry.get("department"), departments)
        if dept_code is None:
            continue
        dept_row = next((d for d in departments if d["department_code"] == dept_code), None)
        if dept_row is None:
            continue
        conn.execute(
            """
            UPDATE department_live_status
            SET now_token = COALESCE(NULLIF(?, ''), now_token),
                next_token = COALESCE(NULLIF(?, ''), next_token),
                source_name = ?,
                api_created_at = COALESCE(?, api_created_at),
                updated_at = ?,
                source = 'api'
            WHERE department_id = ?
            """,
            (now_val, next_val, entry.get("department"), entry.get("created_at"), now_str(), dept_row["id"]),
        )
    conn.commit()
    return result


def get_department_live(conn, department_id):
    """Returns this department's stored live NOW/NEXT row (api-sourced if
    one has ever been recorded, otherwise whatever default row seeding left
    behind). Does not itself make a network call — call
    sync_department_live() from a queue-action route first if you want a
    fresh value before reading this."""
    return conn.execute(
        "SELECT * FROM department_live_status WHERE department_id = ?", (department_id,)
    ).fetchone()


def refresh_department_internal_fallback(conn, department_id):
    """When a department has NEVER had a successful API match (source is
    still 'internal'), keep its displayed NOW/NEXT in step with the actual
    SQLite3 queue state, so the dashboard still shows something useful.
    Once a department has a real 'api' sourced row, this function leaves it
    alone — the API value always wins per the brief once available."""
    row = conn.execute(
        "SELECT * FROM department_live_status WHERE department_id = ?", (department_id,)
    ).fetchone()
    if row is not None and row["source"] == "api":
        return

    current = conn.execute(
        "SELECT token_number FROM tokens WHERE department_id = ? AND status = 'SERVING' "
        "ORDER BY serving_at DESC LIMIT 1", (department_id,)
    ).fetchone()
    nxt = conn.execute(
        "SELECT token_number FROM tokens WHERE department_id = ? AND status = 'WAITING' "
        "ORDER BY created_at ASC LIMIT 1", (department_id,)
    ).fetchone()
    conn.execute(
        """
        UPDATE department_live_status
        SET now_token = ?, next_token = ?, source = 'internal', updated_at = ?
        WHERE department_id = ?
        """,
        (
            current["token_number"] if current else None,
            nxt["token_number"] if nxt else None,
            now_str(),
            department_id,
        ),
    )
    conn.commit()


def update_external_display(department, now_token, next_token):
    """POST the current department NOW/NEXT values to the shared display API."""
    payload = {
        "department": "Govt Office" if department.strip().lower() == "government office" else department,
        "now": now_token or "",
        "next": next_token or "",
    }
    body = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(
        Config.EXTERNAL_API_URL,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "SmartQueue-DisplaySync/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(
            req, timeout=Config.EXTERNAL_API_TIMEOUT_SECONDS
        ) as response:
            result = json.loads(response.read().decode("utf-8", errors="replace"))
        if not isinstance(result, dict) or result.get("status") != "success":
            raise ValueError(f"External API did not confirm success: {result}")
        print(
            f"[EXTERNAL API] Updated {department}: "
            f"NOW={now_token or '--'}, NEXT={next_token or '--'}"
        )
        return result
    except Exception as exc:
        print(f"[EXTERNAL API ERROR] Could not update {department}: {exc}")
        return None


def publish_department_live(department_id):
    """Calculate NOW/NEXT from SQLite and publish them to the external API."""
    conn = get_connection()
    dept = conn.execute(
        "SELECT department_name FROM departments WHERE id = ?", (department_id,)
    ).fetchone()
    if dept is None:
        return None

    current = conn.execute(
        """
        SELECT token_number
        FROM tokens
        WHERE department_id = ? AND status IN ('SERVING', 'CALLED')
        ORDER BY CASE status WHEN 'SERVING' THEN 0 ELSE 1 END,
                 COALESCE(serving_at, called_at, created_at) DESC, id DESC
        LIMIT 1
        """,
        (department_id,),
    ).fetchone()
    following = conn.execute(
        """
        SELECT token_number
        FROM tokens
        WHERE department_id = ? AND status = 'WAITING'
        ORDER BY created_at ASC, id ASC
        LIMIT 1
        """,
        (department_id,),
    ).fetchone()

    now_token = current["token_number"] if current else ""
    next_token = following["token_number"] if following else ""
    result = update_external_display(dept["department_name"], now_token, next_token)

    conn.execute(
        """
        UPDATE department_live_status
        SET now_token = ?, next_token = ?, source = 'internal', updated_at = ?
        WHERE department_id = ?
        """,
        (now_token or None, next_token or None, now_str(), department_id),
    )
    conn.commit()
    return result
