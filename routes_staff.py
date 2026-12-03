"""
Staff-facing routes. EVERY route in this file is department-scoped by URL
(/staff/<dept_code>/...) AND protected by utils.auth.department_login_required,
which re-verifies server-side that the logged-in staff member's
staff.department_id actually matches dept_code before the view runs. Nothing
here ever infers "which department" from a form field or query parameter —
only from the authenticated session, with the URL's dept_code used purely as
the human-readable path and double-checked against it.

For routes that also take a token_id / cat_id (set_status, recall,
toggle_category, rename_category), the row is loaded first and its
department_id is compared against g.department['id'] — so even a staff
member who edits the URL/body to reference another department's token or
category id gets a 403, never a silent cross-department write.
"""
from flask import (
    Blueprint, render_template, request, redirect, url_for, flash, abort,
    jsonify, send_file, g,
)
from datetime import datetime
import io

from db import get_connection
from utils.auth import department_login_required, create_staff
from utils.queue_logic import change_status, recall_token, call_next_token
from utils.email_notifications import send_call_next_email
from utils import analytics, reports
from utils.external_api import sync_department_live, refresh_department_internal_fallback, get_department_live, publish_department_live

staff_bp = Blueprint("staff", __name__, url_prefix="/staff/<dept_code>")


def _require_own_department(row, label="record"):
    """Abort 403 if a loaded row's department_id doesn't match the
    department the currently-authenticated staff member belongs to."""
    if row is None:
        abort(404)
    if row["department_id"] != g.department["id"]:
        abort(403, description=f"That {label} does not belong to your department.")
    return row


def _sync_live_best_effort():
    """Publish the current department queue to the shared external display API."""
    try:
        publish_department_live(g.department["id"])
    except Exception as error:
        print(f"[EXTERNAL API ERROR] {error}")
    conn = get_connection()
    refresh_department_internal_fallback(conn, g.department["id"])


# ---------- Dashboard ----------

@staff_bp.route("/dashboard")
@department_login_required
def dashboard(dept_code):
    conn = get_connection()
    dept = g.department
    overview = analytics.overview_stats(conn, dept["id"])
    categories = conn.execute(
        "SELECT * FROM service_categories WHERE department_id = ? ORDER BY is_active DESC, id",
        (dept["id"],),
    ).fetchall()
    waiting_queue = conn.execute(
        "SELECT t.*, v.name AS visitor_name, sc.category_name FROM tokens t "
        "JOIN visitors v ON v.id = t.visitor_id JOIN service_categories sc ON sc.id = t.service_category_id "
        "WHERE t.department_id = ? AND t.status IN ('WAITING','CALLED','SERVING') "
        "ORDER BY CASE t.status WHEN 'SERVING' THEN 0 WHEN 'CALLED' THEN 1 ELSE 2 END, t.created_at ASC",
        (dept["id"],),
    ).fetchall()
    refresh_department_internal_fallback(conn, dept["id"])
    live = get_department_live(conn, dept["id"])
    return render_template(
        "staff/dashboard.html", dept=dept, overview=overview, categories=categories,
        waiting_queue=waiting_queue,
        current_token=(live["now_token"] if live and live["now_token"] else "--"),
        next_token=(live["next_token"] if live and live["next_token"] else "--"),
        live_source=(live["source"] if live else "internal"),
        live_updated_at=(live["updated_at"] if live else None),
    )


@staff_bp.route("/registrations")
@department_login_required
def registrations(dept_code):
    dept = g.department
    conn = get_connection()

    q = (request.args.get("q") or "").strip()
    status = request.args.get("status") or ""
    category_id = request.args.get("category_id") or ""
    date_from = request.args.get("date_from") or ""
    date_to = request.args.get("date_to") or ""
    sort = request.args.get("sort") or "created_at_desc"
    page = max(int(request.args.get("page", 1) or 1), 1)
    per_page = 20

    where = ["t.department_id = ?"]
    params = [dept["id"]]
    if q:
        where.append("(t.token_number LIKE ? OR v.name LIKE ? OR v.mobile LIKE ? OR v.email LIKE ?)")
        params += [f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%"]
    if status:
        where.append("t.status = ?")
        params.append(status)
    if category_id:
        where.append("t.service_category_id = ? AND t.service_category_id IN "
                      "(SELECT id FROM service_categories WHERE department_id = ?)")
        params += [category_id, dept["id"]]
    if date_from:
        where.append("date(t.created_at) >= ?")
        params.append(date_from)
    if date_to:
        where.append("date(t.created_at) <= ?")
        params.append(date_to)

    sort_map = {
        "created_at_desc": "t.created_at DESC",
        "created_at_asc": "t.created_at ASC",
        "token_asc": "t.id ASC",
        "token_desc": "t.id DESC",
        "status": "t.status ASC, t.created_at DESC",
    }
    order_by = sort_map.get(sort, sort_map["created_at_desc"])
    where_sql = " AND ".join(where)

    total = conn.execute(
        f"SELECT COUNT(*) c FROM tokens t JOIN visitors v ON v.id = t.visitor_id WHERE {where_sql}", params
    ).fetchone()["c"]
    rows = conn.execute(
        f"""
        SELECT t.*, v.name AS visitor_name, v.mobile AS visitor_mobile, v.email AS visitor_email, sc.category_name
        FROM tokens t
        JOIN visitors v ON v.id = t.visitor_id
        JOIN service_categories sc ON sc.id = t.service_category_id
        WHERE {where_sql}
        ORDER BY {order_by}
        LIMIT ? OFFSET ?
        """,
        params + [per_page, (page - 1) * per_page],
    ).fetchall()
    categories = conn.execute(
        "SELECT * FROM service_categories WHERE department_id = ? ORDER BY id", (dept["id"],)
    ).fetchall()

    total_pages = max((total + per_page - 1) // per_page, 1)
    return render_template(
        "staff/registrations.html", dept=dept, rows=rows, categories=categories,
        q=q, status=status, category_id=category_id, date_from=date_from, date_to=date_to,
        sort=sort, page=page, total_pages=total_pages, total=total,
    )


# ---------- Queue management actions ----------

@staff_bp.route("/call-next", methods=["POST"])
@department_login_required
def call_next(dept_code):
    who = g.staff["username"]
    token = call_next_token(g.department["id"], changed_by=who)
    if token is None:
        flash("No visitors are currently waiting in this queue.", "warning")
    else:
        # Queue state is already committed by call_next_token. Email failure
        # must never undo the staff action or block the department queue.
        mail_result = send_call_next_email(token["id"])
        if mail_result["status"] == "SENT":
            flash(f"Called token {token['token_number']}. Email notification sent.", "success")
        elif mail_result["status"] == "SKIPPED":
            flash(
                f"Called token {token['token_number']}, but email was not sent: "
                "SMTP settings are not configured yet.",
                "warning",
            )
        else:
            flash(
                f"Called token {token['token_number']}, but email could not be sent. "
                "Check the email configuration and notification log.",
                "warning",
            )
        _sync_live_best_effort()
    return redirect(url_for("staff.dashboard", dept_code=dept_code))


@staff_bp.route("/token/<int:token_id>/status", methods=["POST"])
@department_login_required
def set_status(token_id, dept_code):
    conn = get_connection()
    token_row = conn.execute("SELECT * FROM tokens WHERE id = ?", (token_id,)).fetchone()
    _require_own_department(token_row, "token")

    new_status = request.form.get("status")
    who = g.staff["username"]
    try:
        change_status(token_id, new_status, changed_by=who)
        flash(f"Token moved to {new_status}.", "success")
        if new_status in ("SERVING", "COMPLETED"):
            _sync_live_best_effort()
    except ValueError as e:
        flash(str(e), "danger")
    return redirect(url_for("staff.dashboard", dept_code=dept_code))


@staff_bp.route("/token/<int:token_id>/recall", methods=["POST"])
@department_login_required
def recall(token_id, dept_code):
    conn = get_connection()
    token_row = conn.execute("SELECT * FROM tokens WHERE id = ?", (token_id,)).fetchone()
    _require_own_department(token_row, "token")

    who = g.staff["username"]
    try:
        token = recall_token(token_id, changed_by=who)
        flash(f"Token {token['token_number']} re-announced.", "success")
    except ValueError as e:
        flash(str(e), "danger")
    return redirect(url_for("staff.dashboard", dept_code=dept_code))


# ---------- Service category management ----------

@staff_bp.route("/categories", methods=["POST"])
@department_login_required
def add_category(dept_code):
    dept = g.department
    name = (request.form.get("category_name") or "").strip()
    conn = get_connection()
    if len(name) < 2:
        flash("Category name is too short.", "danger")
    else:
        try:
            conn.execute(
                "INSERT INTO service_categories (department_id, category_name, is_active) VALUES (?, ?, 1)",
                (dept["id"], name),
            )
            conn.commit()
            flash(f"Added service category '{name}'.", "success")
        except Exception:
            flash("That category already exists for this department.", "danger")
    return redirect(url_for("staff.dashboard", dept_code=dept_code))


@staff_bp.route("/category/<int:cat_id>/toggle", methods=["POST"])
@department_login_required
def toggle_category(cat_id, dept_code):
    conn = get_connection()
    cat = conn.execute("SELECT * FROM service_categories WHERE id = ?", (cat_id,)).fetchone()
    _require_own_department(cat, "service category")
    conn.execute(
        "UPDATE service_categories SET is_active = ? WHERE id = ?", (0 if cat["is_active"] else 1, cat_id)
    )
    conn.commit()
    flash("Category updated.", "success")
    return redirect(url_for("staff.dashboard", dept_code=dept_code))


@staff_bp.route("/category/<int:cat_id>/rename", methods=["POST"])
@department_login_required
def rename_category(cat_id, dept_code):
    conn = get_connection()
    cat = conn.execute("SELECT * FROM service_categories WHERE id = ?", (cat_id,)).fetchone()
    _require_own_department(cat, "service category")
    new_name = (request.form.get("category_name") or "").strip()
    if len(new_name) < 2:
        flash("Category name is too short.", "danger")
    else:
        conn.execute("UPDATE service_categories SET category_name = ? WHERE id = ?", (new_name, cat_id))
        conn.commit()
        flash("Category renamed.", "success")
    return redirect(url_for("staff.dashboard", dept_code=dept_code))


# ---------- Analytics (JSON, consumed by Chart.js) — always this department only ----------

@staff_bp.route("/api/charts")
@department_login_required
def charts_api(dept_code):
    conn = get_connection()
    dept_id = g.department["id"]
    range_key = request.args.get("range", "7d")
    start = request.args.get("start")
    end = request.args.get("end")

    payload = {
        "overview": analytics.overview_stats(conn, dept_id),
        "daily_trend": analytics.series_by_day(conn, dept_id, range_key, start, end),
        "status_distribution": analytics.status_distribution(conn, dept_id),
        "service_category_distribution": analytics.service_category_distribution(conn, dept_id),
        "service_category_performance": analytics.service_category_performance(conn, dept_id),
    }
    return jsonify(payload)


@staff_bp.route("/api/live-summary")
@department_login_required
def live_summary(dept_code):
    """Lightweight polling endpoint used by the dashboard to keep the queue
    list / current-next tokens in sync without a full reload."""
    conn = get_connection()
    dept_id = g.department["id"]
    overview = analytics.overview_stats(conn, dept_id)
    waiting_queue = conn.execute(
        "SELECT t.id, t.token_number, t.status, v.name AS visitor_name, sc.category_name, "
        "t.created_at, t.called_at, t.serving_at FROM tokens t "
        "JOIN visitors v ON v.id = t.visitor_id JOIN service_categories sc ON sc.id = t.service_category_id "
        "WHERE t.department_id = ? AND t.status IN ('WAITING','CALLED','SERVING') "
        "ORDER BY CASE t.status WHEN 'SERVING' THEN 0 WHEN 'CALLED' THEN 1 ELSE 2 END, t.created_at ASC",
        (dept_id,),
    ).fetchall()
    refresh_department_internal_fallback(conn, dept_id)
    live = get_department_live(conn, dept_id)
    return jsonify({
        "overview": overview,
        "current_token": (live["now_token"] if live and live["now_token"] else "--"),
        "next_token": (live["next_token"] if live and live["next_token"] else "--"),
        "queue": [dict(r) for r in waiting_queue],
    })


# ---------- Reports & export — always scoped to the logged-in department ----------

@staff_bp.route("/reports")
@department_login_required
def reports_page(dept_code):
    return render_template("staff/reports.html", dept=g.department)


@staff_bp.route("/reports/export")
@department_login_required
def export_report(dept_code):
    conn = get_connection()
    dept = g.department
    start = request.args.get("start") or datetime.now().strftime("%Y-%m-%d")
    end = request.args.get("end") or datetime.now().strftime("%Y-%m-%d")
    fmt = request.args.get("format", "csv")

    rows = reports.build_report_rows(conn, dept["id"], start, end)

    if fmt == "pdf":
        try:
            pdf_bytes = reports.rows_to_pdf(rows, title=f"Queue Report — {dept['department_name']} ({start} to {end})")
        except RuntimeError as e:
            flash(str(e), "danger")
            return redirect(url_for("staff.reports_page", dept_code=dept_code))
        return send_file(
            io.BytesIO(pdf_bytes), mimetype="application/pdf", as_attachment=True,
            download_name=f"queue_report_{dept_code}_{start}_to_{end}.pdf",
        )

    csv_bytes = reports.rows_to_csv(rows)
    return send_file(
        io.BytesIO(csv_bytes), mimetype="text/csv", as_attachment=True,
        download_name=f"queue_report_{dept_code}_{start}_to_{end}.csv",
    )


# ---------- Settings (this department's own staff accounts only) ----------

@staff_bp.route("/settings")
@department_login_required
def settings(dept_code):
    conn = get_connection()
    staff_members = conn.execute(
        "SELECT id, username, role, created_at FROM staff WHERE department_id = ? ORDER BY id",
        (g.department["id"],),
    ).fetchall()
    return render_template("staff/settings.html", dept=g.department, staff_members=staff_members)


@staff_bp.route("/settings/add-staff", methods=["POST"])
@department_login_required
def add_staff(dept_code):
    username = (request.form.get("username") or "").strip()
    password = request.form.get("password") or ""
    role = request.form.get("role") or "staff"
    if role not in ("staff", "admin"):
        role = "staff"
    if len(username) < 3 or len(password) < 8:
        flash("Username must be 3+ characters and password 8+ characters.", "danger")
    else:
        try:
            create_staff(g.department["id"], username, password, role)
            flash(f"Staff account '{username}' created for {g.department['department_name']}.", "success")
        except Exception:
            flash("That username is already taken in this department.", "danger")
    return redirect(url_for("staff.settings", dept_code=dept_code))
