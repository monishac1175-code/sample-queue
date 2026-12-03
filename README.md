# Smart Queue Management System

A queue management platform for four **independent** departments —
**Hospital, Bank, Restaurant, Government Office** — each with its own
visitor registration, its own staff portal (independent login sessions,
independent dashboards, independent reports), and department-specific
NOW/NEXT values sourced from a shared external display API.

- **Backend:** Python Flask
- **Database:** SQLite3 only (`smart_queue.db`) — no MySQL, no Firebase
- **Frontend:** HTML5, CSS3 (custom, Bootstrap 5), vanilla JavaScript, Chart.js
- **IoT (optional, visitor-display only — not part of the staff side):**
  one ESP32 + one shared I2C LCD (`esp32/smart_queue_lcd.ino`)

---

## 1. What changed in this update

This is an update of the existing project, not a rewrite from scratch. The
core queue engine (`utils/queue_logic.py`), analytics (`utils/analytics.py`),
and CSV/PDF reporting (`utils/reports.py`) are preserved from the previous
version. The following was added/changed to meet the four-department
isolation requirements:

- **Department-scoped staff accounts.** `staff.department_id` ties every
  account to exactly one department (`UNIQUE(department_id, username)`).
- **Independent staff sessions.** `session["staff"]` is a dict keyed by
  department code (see `utils/auth.py`). Logging into Hospital, Bank,
  Restaurant and Government Office in the same browser creates four
  independent entries; logging out of one (`/staff/<dept>/logout`) removes
  only that entry; visiting the homepage or another department's dashboard
  never clears any of them.
- **Server-side access boundary on every staff route.** Every
  `/staff/<dept_code>/...` route re-derives the authenticated staff
  member's department from the database on each request
  (`department_login_required` in `utils/auth.py`), and every route that
  also takes a `token_id`/`cat_id` loads that row first and 403s if its
  `department_id` doesn't match — so changing a URL, form field, or query
  parameter can never read or write another department's data.
- **No combined "all departments" staff dashboard.** Each department's
  dashboard, registrations table, reports, and analytics are scoped to
  that department only, start to finish.
- **Department-specific external-API mapping.** `utils/external_api.py`
  resolves the single external feed's `department` field (e.g.
  `"Orthopedics"`) back to the correct parent department and updates only
  that department's stored NOW/NEXT row — every other department's last
  valid value is left untouched. See `docs/API_NOTES.md`.
- **IoT/hardware removed from the staff side.** The former "IoT Device
  Monitoring" staff page and nav item are gone. The staff application now
  covers only: registration data, token queue, NOW/NEXT, reports,
  analytics, and record downloads — no ESP32/LCD references anywhere in
  the staff UI.
- **White + light-yellow staff dashboard theme**, redesigned with two
  focused charts (daily trend + status distribution) per department
  instead of eight, consistent navigation, and a dedicated NOW/NEXT panel.
- **No invented default credentials.** First run prints a one-time setup
  link per department (`/staff/<dept_code>/setup`), which only works while
  that department has zero staff accounts.

---

## 2. Project Structure

```
smart_queue/
├── app.py                     # App factory, blueprint registration, bootstrap
├── config.py                  # Departments, categories, API keyword map, colors
├── db.py                      # SQLite3 connection handling + schema + seeding + migration
├── requirements.txt
├── .env.example
├── routes_visitor.py          # Visitor registration, confirmation, tracking pages
├── routes_staff_auth.py       # Portal chooser, per-department login/logout/setup
├── routes_staff.py            # Department-scoped dashboards, queue ops, reports, settings
├── routes_api.py              # JSON APIs: visitor tracking poll + display feed (ESP32)
├── utils/
│   ├── auth.py                  # Password hashing, independent per-department sessions
│   ├── queue_logic.py           # Token generation, status transitions, tracking info
│   ├── analytics.py             # All Chart.js data aggregation (SQLite3-backed)
│   ├── external_api.py          # aislyntech.com feed integration, department mapping, caching
│   └── reports.py               # CSV / PDF report generation
├── templates/
│   ├── base.html
│   ├── errors/                  # 403 / 404 / 500 pages
│   ├── visitor/                 # Public-facing pages
│   └── staff/                   # Staff portal pages (portal_select, login, setup, dashboard, ...)
├── static/
│   ├── css/style.css            # Navy/teal visitor theme + white/light-yellow staff theme
│   └── js/app.js                # Chart helpers + polling
├── esp32/
│   └── smart_queue_lcd.ino      # Optional ESP32 firmware for a shared visitor-facing LCD
└── docs/
    ├── API_NOTES.md             # External API verification notes & department mapping
    └── LCD_SETUP.md             # Wiring, libraries, configuration, test checklist
```

---

## 3. Installation

Requires **Python 3.10+**.

```bash
cd smart_queue
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

(Optional) copy and edit the environment file:

```bash
cp .env.example .env
# edit .env — set a real SECRET_KEY before going live
```

---

## 4. Running the app

```bash
python app.py
```

The app starts on `http://0.0.0.0:5000` by default (set `PORT` to change
it). On first run it will:

1. Create `smart_queue.db` and all tables automatically (including a
   migration step that adds `staff.department_id` if you're upgrading an
   older copy of this database — existing rows are preserved, not
   dropped).
2. Seed the four departments, their token prefixes (`H-`, `B-`, `R-`,
   `G-`), and each department's default service categories.
3. Print a one-time setup link for every department that has **zero**
   staff accounts, e.g.:
   ```
   [smart_queue] Visit /staff/<department_code>/setup once for each to create its first admin account:
   [smart_queue]   /staff/hospital/setup
   [smart_queue]   /staff/bank/setup
   [smart_queue]   /staff/restaurant/setup
   [smart_queue]   /staff/government/setup
   ```
   **No default username/password is ever created.** Visit each link once
   to set that department's first real admin account and password (8+
   characters). The link stops working the moment an account exists for
   that department — add further staff from inside that department's own
   Settings page afterwards.

Open:
- **Visitor site:** `http://localhost:5000/`
- **Staff portal chooser:** `http://localhost:5000/staff/`
- **Per-department login:** `http://localhost:5000/staff/<dept_code>/login`
  (`dept_code` is one of `hospital`, `bank`, `restaurant`, `government`)

---

## 5. Running in production

```bash
pip install gunicorn
gunicorn -w 4 -b 0.0.0.0:5000 app:app
```

Put Nginx in front of it for TLS and static file serving, and run it under
systemd (or your platform's process manager). Set `SQMS_SECRET_KEY` to a
real random value — don't rely on the auto-generated development key.

**On GoDaddy shared hosting:** this will NOT run there — shared hosting on
GoDaddy only supports PHP/MySQL with no persistent Python process. Deploy
this Flask app on a VM/EC2 instance, a PaaS that supports Python (Render,
Railway, PythonAnywhere, etc.), or similar.

---

## 6. Using the system

### Visitor flow
1. Visit `/` — four department cards (Hospital, Bank, Restaurant,
   Government Office), each with a short description, its active service
   categories, a **Register / Get Token** button, and a **Track Token**
   button. A **Staff Login** button is always visible in the top-right.
2. Register → a token (e.g. `H-101`) is generated in that department's own
   sequence, shown on a confirmation page with a tracking link.
3. `/track` (or the direct link) shows live status, department-specific
   NOW/NEXT, queue position, and estimated wait — refreshing automatically.

### Staff flow
1. `/staff/` — pick a department (shows which ones this browser is already
   signed into).
2. `/staff/<dept>/login` — sign in. This session is independent of every
   other department: you can be logged into all four at once in the same
   browser, and `/staff/<dept>/logout` only ends that one.
3. **Dashboard** — this department's NOW/NEXT (with its source: External
   API or Internal Queue), key stats, **Call Next / Mark Serving / Mark
   Complete / Mark No-Show / Recall**, service category management, and
   two charts (daily trend, status distribution) — this department's data
   only.
4. **Registrations** — searchable, filterable, sortable, paginated record
   table, this department only.
5. **Reports** — date-range CSV/PDF export, this department only.
6. **Settings** — this department's own staff accounts, and a form to add
   more (new accounts are always created in the department the person
   adding them is logged into — there is no way to create an account for a
   different department from here).

---

## 7. Database

Single file: `smart_queue.db`, created automatically. Tables: `staff`
(now department-scoped), `departments`, `token_counters`,
`service_categories`, `visitors`, `tokens`, `queue_history`,
`daily_reports`, `department_live_status` (persists each department's
NOW/NEXT across restarts), `api_logs` — see `db.py` for full schema,
foreign keys, indexes, and the additive migration for databases created by
the previous (non-department-scoped) version of this project.

Token numbers are generated inside an immediate-mode SQLite transaction
against a dedicated `token_counters` table (not `SELECT MAX(...)+1`), so
concurrent registrations for the same department cannot collide.

Historical records (`COMPLETED`, `NO-SHOW`) are never deleted — only new
rows are added, and `queue_history` logs every status transition for
audit purposes.

---

## 8. External API integration

See **`docs/API_NOTES.md`** for the full write-up. In short: one shared
endpoint (`https://aislyntech.com/Asy/25-update.php`) is polled right
after a token is called or completed in a department; its `department`
field is mapped back to the correct parent department (Hospital / Bank /
Restaurant / Government Office); only that department's stored NOW/NEXT
row is updated; every other department's last valid value is left
untouched; failures of any kind leave the stored table exactly as it was.
**Verify the endpoint from a machine with normal internet access before
depending on it in production** — the notes explain exactly what to check.

---

## 9. ESP32 + shared LCD (optional, not part of the staff application)

See **`docs/LCD_SETUP.md`** and `esp32/smart_queue_lcd.ino`. This is a
purely optional, visitor-facing physical display; it polls
`GET /api/display/<department_code>` and has no staff-side UI or
dependency — per the brief, no IoT/hardware features exist anywhere in the
staff portal.

---

## 10. Security notes

- Passwords are hashed with Werkzeug's `generate_password_hash`
  (PBKDF2-SHA256), never stored in plaintext.
- Staff sessions are server-side-verified Flask sessions with an 8-hour
  lifetime, HttpOnly + SameSite=Lax cookies; every request re-checks the
  authenticated staff member's `department_id` against the URL's
  `dept_code` in the database — never trusted from the session alone.
- Every route touching a specific token or service-category row re-loads
  that row and 403s if it doesn't belong to the authenticated staff
  member's department — this cannot be bypassed by editing the URL, a
  hidden form field, or a query parameter.
- All state-changing staff forms are CSRF-protected via Flask-WTF.
- All SQL is parameterized — no string-built queries.
- The ESP32-facing `/api/*` blueprint is CSRF-exempt by design (read-only,
  GET-only, no browser session involved); every other state-changing
  route stays protected.
- Visitor tracking pages only ever expose the visitor's own token,
  department, category, and queue position — never other visitors' names
  or mobile numbers.
- No default admin username/password is ever created — see the one-time
  `/staff/<dept>/setup` flow above.

**Before production use:** set a real `SQMS_SECRET_KEY` and serve over
HTTPS (e.g. via Nginx + a certificate).

---

## 11. What was tested

Via Flask's test client: visitor registration in all four departments with
independent token sequences; confirmation + tracking pages; staff
first-time setup (and that it correctly refuses once an account exists);
independent login/logout across all four department portals in the same
session (logging into one does not disturb another, logging out of one
leaves the others active); cross-department access attempts on
registrations, token-status, and category routes by editing IDs/URLs
(confirmed 403); Call Next → Mark Serving → Mark Complete → Mark No-Show
transitions, scoped per department; the registrations table with filters;
CSV export; PDF export; the external display feed mapping logic
(department-name and keyword matching, including the brief's own
"Orthopedics" → Hospital example) with mocked responses; persistence of
`department_live_status` across a process restart; and the `/api/display`
endpoint's internal-queue fallback.

**Not independently tested** (requires live network access this build
environment doesn't have): the real behavior of
`aislyntech.com/Asy/25-update.php` itself, and the ESP32 firmware running
on physical hardware. See `docs/API_NOTES.md` and `docs/LCD_SETUP.md` for
exactly what to verify once you have that access.


## Email notifications (Gmail SMTP)

The registration form now requires the customer's email address. When a department's
staff member clicks **Call Next**, the system emails only the customer attached to
the token that was just called. The message says:

> Your token H-102 is next! Please proceed to the counter. It is your turn now.

Email sending is best-effort: a mail server error does not undo the queue call.
Every attempt is recorded in the SQLite `email_notification_logs` table.

### Configure the shared sender (current setup)

1. Enable 2-Step Verification on the Gmail account.
2. Create a Google **App Password** for this application (use the 16-character
   app password, not your normal Gmail login password).
3. Put the settings in the project's `.env` file:

```env
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_EMAIL=champareddy19@gmail.com
SMTP_PASSWORD=YOUR_16_CHARACTER_GMAIL_APP_PASSWORD
SMTP_USE_TLS=true
SMTP_TIMEOUT_SECONDS=15
```

4. Install dependencies and restart Flask:

```bash
pip install -r requirements.txt
python app.py
```

Do not share the App Password or commit a real `.env` file to a public repository.
The included `.env` contains a placeholder and must be updated on the machine
where the app runs.

### Add separate department sender accounts later

The code already supports department-specific sender credentials. Add the
appropriate variables to `.env`; any department without its own credentials
continues using the shared `SMTP_EMAIL` / `SMTP_PASSWORD` account:

```env
SMTP_EMAIL_HOSPITAL=hospital@gmail.com
SMTP_PASSWORD_HOSPITAL=HOSPITAL_GMAIL_APP_PASSWORD

SMTP_EMAIL_BANK=bank@gmail.com
SMTP_PASSWORD_BANK=BANK_GMAIL_APP_PASSWORD

SMTP_EMAIL_RESTAURANT=restaurant@gmail.com
SMTP_PASSWORD_RESTAURANT=RESTAURANT_GMAIL_APP_PASSWORD

SMTP_EMAIL_GOVERNMENT=government@gmail.com
SMTP_PASSWORD_GOVERNMENT=GOVERNMENT_GMAIL_APP_PASSWORD
```

The recipient email is collected from each customer's registration form and
stored with that visitor record. Multiple customers can therefore receive
separate emails from the same sender account. No Telegram or SMS integration
is included.
