"""
All aggregate-statistics and Chart.js-ready data builders live here.
Every function reads straight from SQLite3 — nothing is hardcoded or
fabricated. department_id=None means "all departments" (used by the main
centralized dashboard); a specific department_id scopes everything to that
department's own dashboard.

Date-range filters: 'today' | '7d' | '30d' | 'month' | ('custom', start, end)
"""
from datetime import datetime, timedelta


def _date_bounds(range_key, start=None, end=None):
    today = datetime.now().date()
    if range_key == "today":
        return today.isoformat(), today.isoformat()
    if range_key == "7d":
        return (today - timedelta(days=6)).isoformat(), today.isoformat()
    if range_key == "30d":
        return (today - timedelta(days=29)).isoformat(), today.isoformat()
    if range_key == "month":
        return today.replace(day=1).isoformat(), today.isoformat()
    if range_key == "custom" and start and end:
        return start, end
    return (today - timedelta(days=6)).isoformat(), today.isoformat()


def _dept_filter(department_id):
    return ("AND department_id = ?", [department_id]) if department_id else ("", [])


def overview_stats(conn, department_id=None):
    clause, params = _dept_filter(department_id)
    today = datetime.now().date().isoformat()
    week_start = (datetime.now().date() - timedelta(days=6)).isoformat()
    month_start = datetime.now().date().replace(day=1).isoformat()

    def count(where, extra_params=None):
        q = f"SELECT COUNT(*) c FROM tokens WHERE 1=1 {clause} AND {where}"
        return conn.execute(q, params + (extra_params or [])).fetchone()["c"]

    stats = {
        "today": count("date(created_at) = ?", [today]),
        "this_week": count("date(created_at) >= ?", [week_start]),
        "this_month": count("date(created_at) >= ?", [month_start]),
        "waiting": count("status = 'WAITING'"),
        "called": count("status = 'CALLED'"),
        "serving": count("status = 'SERVING'"),
        "completed_today": count("status = 'COMPLETED' AND date(completed_at) = ?", [today]),
        "no_show": count("status = 'NO-SHOW'"),
        "total": count("1=1"),
    }

    avg_wait_row = conn.execute(
        f"SELECT AVG((julianday(called_at) - julianday(created_at)) * 24 * 60) a "
        f"FROM tokens WHERE called_at IS NOT NULL {clause}",
        params,
    ).fetchone()
    stats["average_waiting_minutes"] = round(avg_wait_row["a"], 1) if avg_wait_row["a"] else 0.0

    avg_service_row = conn.execute(
        f"SELECT AVG((julianday(completed_at) - julianday(serving_at)) * 24 * 60) a "
        f"FROM tokens WHERE completed_at IS NOT NULL AND serving_at IS NOT NULL {clause}",
        params,
    ).fetchone()
    stats["average_service_minutes"] = round(avg_service_row["a"], 1) if avg_service_row["a"] else 0.0

    return stats


def department_summary_cards(conn):
    depts = conn.execute("SELECT * FROM departments WHERE is_active = 1 ORDER BY id").fetchall()
    cards = []
    for d in depts:
        s = overview_stats(conn, d["id"])
        current = conn.execute(
            "SELECT token_number FROM tokens WHERE department_id = ? AND status = 'SERVING' "
            "ORDER BY serving_at DESC LIMIT 1", (d["id"],)
        ).fetchone()
        nxt = conn.execute(
            "SELECT token_number FROM tokens WHERE department_id = ? AND status = 'WAITING' "
            "ORDER BY created_at ASC LIMIT 1", (d["id"],)
        ).fetchone()
        cards.append({
            "id": d["id"], "code": d["department_code"], "name": d["department_name"],
            "total": s["total"], "waiting": s["waiting"], "serving": s["serving"],
            "completed_today": s["completed_today"],
            "current_token": current["token_number"] if current else "--",
            "next_token": nxt["token_number"] if nxt else "--",
        })
    return cards


def series_by_day(conn, department_id, range_key, start=None, end=None):
    clause, params = _dept_filter(department_id)
    d_start, d_end = _date_bounds(range_key, start, end)
    rows = conn.execute(
        f"SELECT date(created_at) d, COUNT(*) c FROM tokens WHERE date(created_at) BETWEEN ? AND ? {clause} "
        f"GROUP BY date(created_at) ORDER BY d",
        [d_start, d_end] + params,
    ).fetchall()
    by_day = {r["d"]: r["c"] for r in rows}
    labels, values = [], []
    cur = datetime.strptime(d_start, "%Y-%m-%d").date()
    end_d = datetime.strptime(d_end, "%Y-%m-%d").date()
    while cur <= end_d:
        key = cur.isoformat()
        labels.append(cur.strftime("%d %b"))
        values.append(by_day.get(key, 0))
        cur += timedelta(days=1)
    return {"labels": labels, "values": values}


def series_by_month(conn, department_id, months=6):
    clause, params = _dept_filter(department_id)
    rows = conn.execute(
        f"SELECT strftime('%Y-%m', created_at) m, COUNT(*) c FROM tokens "
        f"WHERE created_at >= datetime('now', ?) {clause} GROUP BY m ORDER BY m",
        [f"-{months} months"] + params,
    ).fetchall()
    return {"labels": [r["m"] for r in rows], "values": [r["c"] for r in rows]}


def department_comparison(conn, range_key="30d", start=None, end=None):
    d_start, d_end = _date_bounds(range_key, start, end)
    rows = conn.execute(
        "SELECT dp.department_name n, COUNT(t.id) c FROM departments dp "
        "LEFT JOIN tokens t ON t.department_id = dp.id AND date(t.created_at) BETWEEN ? AND ? "
        "WHERE dp.is_active = 1 GROUP BY dp.id ORDER BY dp.id",
        [d_start, d_end],
    ).fetchall()
    return {"labels": [r["n"] for r in rows], "values": [r["c"] for r in rows]}


def status_distribution(conn, department_id=None):
    clause, params = _dept_filter(department_id)
    rows = conn.execute(
        f"SELECT status, COUNT(*) c FROM tokens WHERE 1=1 {clause} GROUP BY status", params
    ).fetchall()
    order = ["WAITING", "CALLED", "SERVING", "COMPLETED", "NO-SHOW"]
    by_status = {r["status"]: r["c"] for r in rows}
    return {"labels": order, "values": [by_status.get(s, 0) for s in order]}


def peak_hours(conn, department_id=None, range_key="30d", start=None, end=None):
    clause, params = _dept_filter(department_id)
    d_start, d_end = _date_bounds(range_key, start, end)
    rows = conn.execute(
        f"SELECT strftime('%H', created_at) h, COUNT(*) c FROM tokens "
        f"WHERE date(created_at) BETWEEN ? AND ? {clause} GROUP BY h ORDER BY h",
        [d_start, d_end] + params,
    ).fetchall()
    by_hour = {r["h"]: r["c"] for r in rows}
    labels = [f"{h:02d}:00" for h in range(24)]
    values = [by_hour.get(f"{h:02d}", 0) for h in range(24)]
    return {"labels": labels, "values": values}


def completed_vs_pending(conn, department_id=None):
    clause, params = _dept_filter(department_id)
    completed = conn.execute(
        f"SELECT COUNT(*) c FROM tokens WHERE status = 'COMPLETED' {clause}", params
    ).fetchone()["c"]
    pending = conn.execute(
        f"SELECT COUNT(*) c FROM tokens WHERE status IN ('WAITING','CALLED','SERVING') {clause}", params
    ).fetchone()["c"]
    return {"labels": ["Completed", "Pending"], "values": [completed, pending]}


def department_avg_wait_comparison(conn):
    rows = conn.execute(
        "SELECT dp.department_name n, AVG((julianday(t.called_at) - julianday(t.created_at)) * 24 * 60) a "
        "FROM departments dp LEFT JOIN tokens t ON t.department_id = dp.id AND t.called_at IS NOT NULL "
        "WHERE dp.is_active = 1 GROUP BY dp.id ORDER BY dp.id"
    ).fetchall()
    return {"labels": [r["n"] for r in rows], "values": [round(r["a"], 1) if r["a"] else 0 for r in rows]}


def service_category_distribution(conn, department_id):
    rows = conn.execute(
        "SELECT sc.category_name n, COUNT(t.id) c FROM service_categories sc "
        "LEFT JOIN tokens t ON t.service_category_id = sc.id "
        "WHERE sc.department_id = ? AND sc.is_active = 1 GROUP BY sc.id ORDER BY sc.id",
        (department_id,),
    ).fetchall()
    return {"labels": [r["n"] for r in rows], "values": [r["c"] for r in rows]}


def service_category_performance(conn, department_id):
    rows = conn.execute(
        """
        SELECT sc.category_name n,
               COUNT(t.id) total,
               SUM(CASE WHEN t.status='COMPLETED' THEN 1 ELSE 0 END) completed,
               SUM(CASE WHEN t.status='WAITING' THEN 1 ELSE 0 END) waiting,
               AVG(CASE WHEN t.called_at IS NOT NULL
                        THEN (julianday(t.called_at) - julianday(t.created_at)) * 24 * 60 END) avg_wait
        FROM service_categories sc
        LEFT JOIN tokens t ON t.service_category_id = sc.id
        WHERE sc.department_id = ? AND sc.is_active = 1
        GROUP BY sc.id ORDER BY sc.id
        """,
        (department_id,),
    ).fetchall()
    return [
        {
            "name": r["n"], "total": r["total"] or 0, "completed": r["completed"] or 0,
            "waiting": r["waiting"] or 0,
            "avg_wait": round(r["avg_wait"], 1) if r["avg_wait"] else 0,
        }
        for r in rows
    ]


def most_requested_service(conn, department_id):
    row = conn.execute(
        "SELECT sc.category_name n, COUNT(t.id) c FROM service_categories sc "
        "JOIN tokens t ON t.service_category_id = sc.id "
        "WHERE sc.department_id = ? GROUP BY sc.id ORDER BY c DESC LIMIT 1",
        (department_id,),
    ).fetchone()
    return row["n"] if row else None
