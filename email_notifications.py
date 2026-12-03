"""
Email notifications for Smart Queue Management System.

A shared SMTP sender is used by default. To move to one sender per
department later, define SMTP_EMAIL_HOSPITAL / SMTP_PASSWORD_HOSPITAL,
SMTP_EMAIL_BANK / SMTP_PASSWORD_BANK, SMTP_EMAIL_RESTAURANT /
SMTP_PASSWORD_RESTAURANT, and SMTP_EMAIL_GOVERNMENT /
SMTP_PASSWORD_GOVERNMENT. Each department automatically prefers its own
credentials and falls back to the shared SMTP_EMAIL / SMTP_PASSWORD.
"""
import os
import smtplib
from email.message import EmailMessage

from config import Config
from db import get_connection


def _smtp_settings(department_code):
    suffix = (department_code or "").upper().replace("-", "_")
    sender = os.environ.get(f"SMTP_EMAIL_{suffix}") or Config.SMTP_EMAIL
    password = os.environ.get(f"SMTP_PASSWORD_{suffix}") or Config.SMTP_PASSWORD
    return sender.strip(), password


def send_call_next_email(token_id):
    """Send the 'your turn is next' email for the exact token called.

    Returns a small result dict. SMTP failures are deliberately caught so
    they never roll back or interrupt the queue state transition.
    """
    conn = get_connection()
    row = conn.execute(
        """
        SELECT t.id AS token_id, t.token_number, v.id AS visitor_id,
               v.name AS visitor_name, v.email AS visitor_email,
               d.id AS department_id, d.department_name, d.department_code
        FROM tokens t
        JOIN visitors v ON v.id = t.visitor_id
        JOIN departments d ON d.id = t.department_id
        WHERE t.id = ?
        """,
        (token_id,),
    ).fetchone()

    if row is None:
        return {"status": "FAILED", "error": "Token/customer record not found."}

    recipient = (row["visitor_email"] or "").strip()
    sender, password = _smtp_settings(row["department_code"])
    subject = f"Your Token {row['token_number']} Is Next!"
    body = (
        f"Hello {row['visitor_name']},\n\n"
        f"Your token {row['token_number']} is next!\n\n"
        "Please proceed to the counter. It is your turn now.\n\n"
        f"Department: {row['department_name']}\n\n"
        "Thank you for using Smart Queue Management System."
    )

    status = "FAILED"
    error_message = None

    if not recipient:
        error_message = "No customer email address is saved for this registration."
    elif not sender or not password:
        status = "SKIPPED"
        error_message = "SMTP sender credentials are not configured."
    else:
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = f"Smart Queue - {row['department_name']} <{sender}>"
        message["To"] = recipient
        message.set_content(body)
        try:
            with smtplib.SMTP(
                Config.SMTP_HOST,
                Config.SMTP_PORT,
                timeout=Config.SMTP_TIMEOUT_SECONDS,
            ) as smtp:
                if Config.SMTP_USE_TLS:
                    smtp.starttls()
                smtp.login(sender, password)
                smtp.send_message(message)
            status = "SENT"
        except Exception as exc:
            error_message = str(exc)[:1000]

    conn.execute(
        """
        INSERT INTO email_notification_logs
            (token_id, visitor_id, department_id, recipient_email,
             sender_email, subject, status, error_message)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row["token_id"], row["visitor_id"], row["department_id"],
            recipient or None, sender or None, subject, status, error_message,
        ),
    )
    conn.commit()
    return {"status": status, "error": error_message, "recipient": recipient}
