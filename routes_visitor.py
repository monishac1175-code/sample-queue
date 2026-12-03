from flask import Blueprint, render_template, request, redirect, url_for, flash, abort
import re

from db import get_connection
from utils.queue_logic import generate_token, get_tracking_info
from utils.external_api import publish_department_live

visitor_bp = Blueprint("visitor", __name__)


@visitor_bp.route("/")
def home():
    conn = get_connection()
    departments = conn.execute(
        "SELECT * FROM departments WHERE is_active = 1 ORDER BY id"
    ).fetchall()
    services_by_dept = {}
    for d in departments:
        cats = conn.execute(
            "SELECT category_name FROM service_categories WHERE department_id = ? AND is_active = 1 "
            "ORDER BY id LIMIT 4",
            (d["id"],),
        ).fetchall()
        services_by_dept[d["id"]] = [c["category_name"] for c in cats]
    return render_template("visitor/home.html", departments=departments, services_by_dept=services_by_dept)


@visitor_bp.route("/register/<dept_code>", methods=["GET", "POST"])
def register(dept_code):
    conn = get_connection()
    dept = conn.execute(
        "SELECT * FROM departments WHERE department_code = ? AND is_active = 1", (dept_code,)
    ).fetchone()
    if dept is None:
        abort(404)
    categories = conn.execute(
        "SELECT * FROM service_categories WHERE department_id = ? AND is_active = 1 ORDER BY id",
        (dept["id"],),
    ).fetchall()

    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        mobile = (request.form.get("mobile") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        category_id = request.form.get("service_category_id")

        errors = []
        if len(name) < 2:
            errors.append("Please enter the visitor's full name.")
        if not mobile.isdigit() or not (7 <= len(mobile) <= 15):
            errors.append("Please enter a valid mobile number (digits only, 7-15 digits).")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            errors.append("Please enter a valid email address.")
        if not category_id or not category_id.isdigit():
            errors.append("Please select a service category.")

        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("visitor/register.html", department=dept, categories=categories, form=request.form)

        try:
            result = generate_token(dept["id"], int(category_id), name, mobile, email)
            publish_department_live(dept["id"])
        except ValueError as e:
            flash(str(e), "danger")
            return render_template("visitor/register.html", department=dept, categories=categories, form=request.form)

        return redirect(url_for("visitor.confirmation", tracking_code=result["tracking_code"]))

    return render_template("visitor/register.html", department=dept, categories=categories, form={})


@visitor_bp.route("/confirmation/<tracking_code>")
def confirmation(tracking_code):
    conn = get_connection()
    token = conn.execute("SELECT * FROM tokens WHERE tracking_code = ?", (tracking_code,)).fetchone()
    if token is None:
        abort(404)
    info = get_tracking_info(conn, token)
    return render_template("visitor/confirmation.html", info=info, tracking_code=tracking_code)


@visitor_bp.route("/track", methods=["GET", "POST"])
def track_lookup():
    if request.method == "POST":
        code = (request.form.get("code") or "").strip().upper()
        conn = get_connection()
        token = conn.execute(
            "SELECT * FROM tokens WHERE tracking_code = ? OR token_number = ?", (code, code)
        ).fetchone()
        if token is None:
            flash("No registration found for that token number or tracking code.", "danger")
            return render_template("visitor/track_lookup.html")
        return redirect(url_for("visitor.track", tracking_code=token["tracking_code"]))
    return render_template("visitor/track_lookup.html")


@visitor_bp.route("/track/<tracking_code>")
def track(tracking_code):
    conn = get_connection()
    token = conn.execute("SELECT * FROM tokens WHERE tracking_code = ?", (tracking_code,)).fetchone()
    if token is None:
        abort(404)
    info = get_tracking_info(conn, token)
    return render_template("visitor/track.html", info=info, tracking_code=tracking_code)
