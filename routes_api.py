"""
Routes consumed by machines rather than browsers-with-forms:
  * /api/track/<code>   — polled by the visitor tracking page's JS (no
                           manual refresh needed) and usable by any client.
  * /api/display/<code> — polled by an ESP32/LCD every 2-3s for a
                           department's shared display. <code> is a
                           department_code (hospital/bank/restaurant/
                           government). Served from department_live_status
                           (API-sourced when available, our own live queue
                           state otherwise) — see utils/external_api.py.
"""
from flask import Blueprint, jsonify, abort

from db import get_connection
from utils.queue_logic import get_tracking_info
from utils.external_api import get_department_live, refresh_department_internal_fallback

api_bp = Blueprint("api", __name__, url_prefix="/api")


@api_bp.route("/track/<tracking_code>")
def track_json(tracking_code):
    conn = get_connection()
    token = conn.execute("SELECT * FROM tokens WHERE tracking_code = ?", (tracking_code,)).fetchone()
    if token is None:
        return jsonify({"error": "not_found"}), 404
    return jsonify(get_tracking_info(conn, token))


@api_bp.route("/display/<dept_code>")
def display_feed(dept_code):
    """Single endpoint an ESP32/LCD calls per department. Returns exactly
    what the display needs: department name, NOW token, NEXT token — this
    department's own row from department_live_status, which is updated
    from the external API whenever this department's queue changes (see
    routes_staff.py) and otherwise mirrors our own live SQLite3 queue
    state, so the display still works even if the external feed is down."""
    conn = get_connection()
    dept = conn.execute(
        "SELECT * FROM departments WHERE department_code = ? AND is_active = 1", (dept_code,)
    ).fetchone()
    if dept is None:
        abort(404)

    refresh_department_internal_fallback(conn, dept["id"])
    live = get_department_live(conn, dept["id"])
    return jsonify({
        "department": dept["department_name"],
        "now": (live["now_token"] if live and live["now_token"] else "--"),
        "next": (live["next_token"] if live and live["next_token"] else "--"),
        "source": live["source"] if live else "internal",
        "updated_at": live["updated_at"] if live else None,
    })

@api_bp.route("/display/all")
def display_all():
    """Return live display information for all active departments."""

    conn = get_connection()

    depts = conn.execute(
        """
        SELECT id, department_code, department_name
        FROM departments
        WHERE is_active = 1
        ORDER BY id
        """
    ).fetchall()

    departments = {}

    for dept in depts:
        refresh_department_internal_fallback(conn, dept["id"])

        live = get_department_live(conn, dept["id"])

        departments[dept["department_code"]] = {
            "department": dept["department_name"],
            "now": (
                live["now_token"]
                if live and live["now_token"]
                else "--"
            ),
            "next": (
                live["next_token"]
                if live and live["next_token"]
                else "--"
            ),
            "source": live["source"] if live else "internal",
            "updated_at": live["updated_at"] if live else None
        }

    return jsonify({
        "departments": departments
    })
