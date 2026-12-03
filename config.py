
import os
from datetime import timedelta

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))
except ImportError:
    pass

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


class Config:
    SECRET_KEY = os.environ.get(
        "SQMS_SECRET_KEY",
        "dev-secret-change-in-production-" + os.urandom(8).hex()
    )

    DATABASE_PATH = os.path.join(BASE_DIR, "smart_queue.db")

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"

    # Email notifications
    SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
    SMTP_EMAIL = os.environ.get("SMTP_EMAIL", "")
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    SMTP_USE_TLS = os.environ.get(
        "SMTP_USE_TLS", "true"
    ).lower() in ("1", "true", "yes")

    SMTP_TIMEOUT_SECONDS = int(
        os.environ.get("SMTP_TIMEOUT_SECONDS", "15")
    )

    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)

    # Optional staff setup security token
    SETUP_TOKEN = os.environ.get("SQMS_SETUP_TOKEN", "")

    # External NOW/NEXT display API
    EXTERNAL_API_URL = os.environ.get(
        "SQMS_EXTERNAL_API_URL",
        "https://aislyntech.com/Asy/25-update.php"
    )

    EXTERNAL_API_TIMEOUT_SECONDS = 5
    EXTERNAL_API_POLL_SECONDS = 10

    # Department codes and token prefixes
    DEPARTMENTS = [
        {
            "code": "hospital",
            "name": "Hospital",
            "prefix": "H",
            "start": 1,
            "description": "Consultations, diagnostics and in-patient services.",
            "icon": "bi-heart-pulse-fill"
        },
        {
            "code": "bank",
            "name": "Bank",
            "prefix": "B",
            "start": 1,
            "description": "Account services, cash counter and customer support.",
            "icon": "bi-bank2"
        },
        {
            "code": "restaurant",
            "name": "Restaurant",
            "prefix": "R",
            "start": 1,
            "description": "Table service, takeaway and order collection.",
            "icon": "bi-cup-hot-fill"
        },
        {
            "code": "government",
            "name": "Government Office",
            "prefix": "G",
            "start": 1,
            "description": "Document, certificate and public-enquiry services.",
            "icon": "bi-bank"
        },
    ]

    # Department service categories
    DEFAULT_SERVICE_CATEGORIES = {
        "hospital": [
            "General Consultation",
            "Orthopedics",
            "Dental",
            "Laboratory",
            "Cardiology",
            "Other Services"
        ],

        "bank": [
            "Account Services",
            "Cash Counter",
            "Customer Support",
            "Loan Services",
            "Other Services"
        ],

        "restaurant": [
            "Table Service",
            "Takeaway",
            "Order Collection",
            "Customer Support"
        ],

        "government": [
            "Document Services",
            "Certificate Services",
            "Public Enquiry",
            "Application Services",
            "Other Services"
        ],
    }

    # External API department name mapping
    # Exact department name is checked first.
    # Otherwise, matching keywords identify the parent department.

    DEPARTMENT_API_KEYWORDS = {
        "hospital": [
            "hospital",
            "orthopedic",
            "cardiology",
            "dental",
            "laboratory",
            "medical",
            "clinic",
            "consultation",
            "patient",
            "pharmacy",
        ],

        "bank": [
            "bank",
            "account services",
            "cash counter",
            "loan",
            "teller",
            "banking",
            "deposit",
            "withdrawal",
        ],

        "restaurant": [
            "restaurant",
            "table service",
            "takeaway",
            "order collection",
            "dining",
            "kitchen",
            "food",
        ],

        "government": [
            "government",
            "government office",
            "govt office",
            "govt",
            "certificate",
            "public enquiry",
            "application services",
            "document services",
            "municipal",
            "passport",
            "licence",
            "license",
        ],
    }

    # Token status colors
    STATUS_COLORS = {
        "WAITING": "#b45309",
        "CALLED": "#2563eb",
        "SERVING": "#0d9488",
        "COMPLETED": "#15803d",
        "NO-SHOW": "#b91c1c",
    }

    # Default service duration in minutes
    DEFAULT_SERVICE_MINUTES = 8


def department_by_code(code):
    for d in Config.DEPARTMENTS:
        if d["code"] == code:
            return d

    return None
