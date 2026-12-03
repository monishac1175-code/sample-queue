from flask import Blueprint, render_template, request, redirect, url_for, session, flash, abort

from db import get_connection
from config import department_by_code, Config
from utils.auth import verify_staff, login_staff, logout_staff, create_staff, staff_count_for_department

staff_auth_bp = Blueprint("staff_auth", __name__, url_prefix="/staff")


def _dept_or_404(dept_code):
    dept_cfg = department_by_code(dept_code)
    if dept_cfg is None:
        abort(404)
    conn = get_connection()
    dept = conn.execute("SELECT * FROM departments WHERE department_code = ?", (dept_code,)).fetchone()
    if dept is None:
        abort(404)
    return dept


@staff_auth_bp.route("/")
def portal_select():
    """The single, clearly-visible 'Staff Login' entry point linked from the
    visitor homepage — lets a staff member pick which department's portal to
    sign in to. Each department's login below is fully independent."""
    conn = get_connection()
    departments = conn.execute("SELECT * FROM departments WHERE is_active = 1 ORDER BY id").fetchall()
    logged_in = {d["department_code"] for d in departments if (session.get("staff") or {}).get(d["department_code"])}
    return render_template("staff/portal_select.html", departments=departments, logged_in=logged_in)


@staff_auth_bp.route("/<dept_code>/login", methods=["GET", "POST"])
def login(dept_code):
    dept = _dept_or_404(dept_code)

    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        staff = verify_staff(dept["id"], username, password)
        if staff is None:
            flash("Invalid username or password for this department.", "danger")
            return render_template("staff/login.html", dept=dept)
        # Only THIS department's session entry is written — any other
        # department the browser is already logged into is untouched.
        login_staff(dept_code, staff)
        nxt = request.args.get("next")
        return redirect(nxt or url_for("staff.dashboard", dept_code=dept_code))

    return render_template("staff/login.html", dept=dept)


@staff_auth_bp.route("/<dept_code>/logout")
def logout(dept_code):
    _dept_or_404(dept_code)
    # Ends only this department's session; every other department's staff
    # login already present in this browser stays active.
    logout_staff(dept_code)
    flash(f"Logged out of the {dept_code.capitalize()} staff portal.", "success")
    return redirect(url_for("staff_auth.login", dept_code=dept_code))


@staff_auth_bp.route("/<dept_code>/setup", methods=["GET", "POST"])
def setup(dept_code):
    """One-time, self-service initial account creation for a department.
    Only reachable while that department has ZERO staff accounts (and, if
    SQMS_SETUP_TOKEN is configured, only with a matching ?token=... as a
    second factor) — this project never ships or invents a default
    username/password. Once the first account exists, this route 403s and
    all further accounts for that department are created from inside the
    dashboard's Settings page by an already-authenticated staff member."""
    dept = _dept_or_404(dept_code)

    if staff_count_for_department(dept["id"]) > 0:
        abort(403, description="Initial setup has already been completed for this department.")

    if Config.SETUP_TOKEN and request.values.get("token") != Config.SETUP_TOKEN:
        abort(403, description="A valid setup token is required.")

    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        confirm = request.form.get("confirm_password") or ""
        errors = []
        if len(username) < 3:
            errors.append("Username must be at least 3 characters.")
        if len(password) < 8:
            errors.append("Password must be at least 8 characters.")
        if password != confirm:
            errors.append("Passwords do not match.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("staff/setup.html", dept=dept)

        create_staff(dept["id"], username, password, role="admin")
        flash(f"{dept['department_name']} administrator account created. Please log in.", "success")
        return redirect(url_for("staff_auth.login", dept_code=dept_code))

    return render_template("staff/setup.html", dept=dept)
