"""
Department-scoped staff authentication with INDEPENDENT sessions.

Design: rather than one Flask session cookie meaning "logged in as staff
member X" (which is inherently a single identity per browser), the session
dict is namespaced per department:

    session["staff"] = {
        "hospital":   {"id": 3, "username": "priya",  "role": "staff"},
        "bank":       {"id": 7, "username": "ramesh", "role": "admin"},
        ...
    }

This is still one signed cookie (Flask's normal session mechanism — no
extra moving parts, no risk of cookie-name collisions), but each
department's login is an independent entry in that dict:
  * Logging into Hospital only ever writes/reads session["staff"]["hospital"].
  * Logging into Bank afterwards ADDS session["staff"]["bank"] without
    touching "hospital" — logins never overwrite each other.
  * Visiting the public homepage or any other department's dashboard never
    clears this dict.
  * Logging out of one department (staff_logout) deletes ONLY that
    department's key — every other department's session entry is left
    exactly as it was ("do not implement one global logout").

A department's access boundary is always re-derived from
session["staff"][dept_code]["id"] -> staff.department_id in the database on
every request (see department_login_required below) — never trusted from
the URL alone, so changing the URL's dept_code cannot grant access to
another department's data.
"""
from functools import wraps
from flask import session, redirect, url_for, flash, request, g, abort
from werkzeug.security import generate_password_hash, check_password_hash

from db import get_connection


def create_staff(department_id, username, password, role="staff"):
    conn = get_connection()
    conn.execute(
        "INSERT INTO staff (department_id, username, password_hash, role) VALUES (?, ?, ?, ?)",
        (department_id, username.strip(), generate_password_hash(password), role),
    )
    conn.commit()


def staff_count_for_department(department_id):
    conn = get_connection()
    return conn.execute(
        "SELECT COUNT(*) c FROM staff WHERE department_id = ?", (department_id,)
    ).fetchone()["c"]


def verify_staff(department_id, username, password):
    """Looks up a staff member strictly within one department — a Hospital
    username/password can never match a Bank account, even if another
    department happens to have an account with the same username, because
    (department_id, username) is the lookup key."""
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM staff WHERE department_id = ? AND username = ?",
        (department_id, username.strip()),
    ).fetchone()
    if row and check_password_hash(row["password_hash"], password):
        return row
    return None


def _session_staff(dept_code):
    return (session.get("staff") or {}).get(dept_code)


def login_staff(dept_code, staff_row):
    bucket = dict(session.get("staff") or {})
    bucket[dept_code] = {
        "id": staff_row["id"],
        "username": staff_row["username"],
        "role": staff_row["role"],
    }
    session["staff"] = bucket
    session.permanent = True


def logout_staff(dept_code):
    """Ends ONLY this department's session — every other department entry
    in session['staff'] is preserved untouched."""
    bucket = dict(session.get("staff") or {})
    bucket.pop(dept_code, None)
    session["staff"] = bucket


def current_staff(dept_code):
    """Returns the logged-in staff dict for this department (or None), after
    re-verifying server-side that the staff id in the session still belongs
    to this exact department — defends against a stale/tampered session
    surviving a department reassignment."""
    entry = _session_staff(dept_code)
    if not entry:
        return None
    conn = get_connection()
    row = conn.execute(
        "SELECT s.*, d.department_code FROM staff s JOIN departments d ON d.id = s.department_id "
        "WHERE s.id = ?",
        (entry["id"],),
    ).fetchone()
    if row is None or row["department_code"] != dept_code:
        return None
    return row


def department_login_required(view):
    """Route decorator for every /staff/<dept_code>/... view. Verifies the
    session holds a valid login for *this exact* dept_code (from the URL)
    and stashes the authenticated staff row + department row on flask.g for
    the view to use — the view never has to (and never should) trust
    request.form/request.args for which department it's allowed to touch."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        # Flask always dispatches view functions with keyword arguments
        # (one per <converter:name> in the URL rule), so dept_code is
        # always available as a keyword here regardless of where it sits
        # in the URL pattern or in the wrapped view's own signature.
        dept_code = kwargs.get("dept_code")
        from config import department_by_code
        dept_cfg = department_by_code(dept_code)
        if dept_cfg is None:
            abort(404)
        conn = get_connection()
        dept_row = conn.execute(
            "SELECT * FROM departments WHERE department_code = ?", (dept_code,)
        ).fetchone()
        if dept_row is None:
            abort(404)

        staff_row = current_staff(dept_code)
        if staff_row is None:
            flash("Please log in to continue.", "warning")
            return redirect(url_for("staff_auth.login", dept_code=dept_code, next=request.path))

        g.staff = staff_row
        g.department = dept_row
        return view(*args, **kwargs)
    return wrapped
