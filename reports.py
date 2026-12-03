"""
Report generation: builds plain-data report rows from SQLite3 (used by the
Reports page) and renders them as CSV or PDF for download. PDF generation
uses reportlab; if it isn't installed the PDF route falls back to a clear
error rather than silently producing a broken file.
"""
import csv
import io
from datetime import datetime


def build_report_rows(conn, department_id, start, end):
    clause, params = ("AND t.department_id = ?", [department_id]) if department_id else ("", [])
    rows = conn.execute(
        f"""
        SELECT t.token_number, dp.department_name, sc.category_name, t.status,
               t.created_at, t.called_at, t.serving_at, t.completed_at
        FROM tokens t
        JOIN departments dp ON dp.id = t.department_id
        JOIN service_categories sc ON sc.id = t.service_category_id
        WHERE date(t.created_at) BETWEEN ? AND ? {clause}
        ORDER BY t.created_at ASC
        """,
        [start, end] + params,
    ).fetchall()
    return rows


def summarize_rows(rows):
    total = len(rows)
    completed = sum(1 for r in rows if r["status"] == "COMPLETED")
    no_show = sum(1 for r in rows if r["status"] == "NO-SHOW")
    waits = []
    for r in rows:
        if r["called_at"] and r["created_at"]:
            try:
                c = datetime.strptime(r["called_at"], "%Y-%m-%d %H:%M:%S")
                s = datetime.strptime(r["created_at"], "%Y-%m-%d %H:%M:%S")
                waits.append((c - s).total_seconds() / 60)
            except ValueError:
                pass
    avg_wait = round(sum(waits) / len(waits), 1) if waits else 0
    return {"total": total, "completed": completed, "no_show": no_show, "average_waiting_minutes": avg_wait}


def rows_to_csv(rows):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Token Number", "Department", "Service Category", "Status",
        "Registered At", "Called At", "Serving At", "Completed At",
    ])
    for r in rows:
        writer.writerow([
            r["token_number"], r["department_name"], r["category_name"], r["status"],
            r["created_at"] or "", r["called_at"] or "", r["serving_at"] or "", r["completed_at"] or "",
        ])
    return buf.getvalue().encode("utf-8")


def rows_to_pdf(rows, title="Queue Report"):
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import landscape, A4
        from reportlab.lib.units import mm
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
        from reportlab.lib.styles import getSampleStyleSheet
    except ImportError as e:
        raise RuntimeError(
            "PDF export requires the 'reportlab' package. Install it with "
            "`pip install reportlab --break-system-packages`."
        ) from e

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), topMargin=15 * mm, bottomMargin=15 * mm)
    styles = getSampleStyleSheet()
    elements = [Paragraph(title, styles["Title"]), Spacer(1, 8)]

    summary = summarize_rows(rows)
    elements.append(Paragraph(
        f"Total: {summary['total']} &nbsp;&nbsp; Completed: {summary['completed']} &nbsp;&nbsp; "
        f"No-show: {summary['no_show']} &nbsp;&nbsp; Avg wait: {summary['average_waiting_minutes']} min",
        styles["Normal"],
    ))
    elements.append(Spacer(1, 10))

    data = [["Token", "Department", "Service", "Status", "Registered", "Called", "Serving", "Completed"]]
    for r in rows:
        data.append([
            r["token_number"], r["department_name"], r["category_name"], r["status"],
            r["created_at"] or "-", r["called_at"] or "-", r["serving_at"] or "-", r["completed_at"] or "-",
        ])
    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f2a4a")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 7.5),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f1f5f9")]),
    ]))
    elements.append(table)
    doc.build(elements)
    return buf.getvalue()
