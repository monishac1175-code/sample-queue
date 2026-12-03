# External API Notes — `https://aislyntech.com/Asy/25-update.php`

## What was verified, and what wasn't

Before writing `utils/external_api.py`, this endpoint was inspected. The
build/development sandbox this project was updated in has **outbound
network access restricted to a package-registry allowlist** (PyPI, npm,
GitHub, etc.) and does **not** have general internet access to arbitrary
third-party domains such as `aislyntech.com`. That means:

- The endpoint's actual supported HTTP method (GET vs POST), required
  headers/auth, and real-world behavior for all four departments
  (Hospital, Bank, Restaurant, Government Office) **could not be directly
  confirmed from inside this build environment.**
- The integration is therefore built **strictly from the sample response
  given in the project brief**, and is written defensively so it never
  assumes more than that sample guarantees.

**Before relying on this in production, verify from a machine that *can*
reach the public internet:**

```bash
curl -i "https://aislyntech.com/Asy/25-update.php"
```

Check:
1. Does it respond to a plain GET with no parameters (as assumed here), or
   does it require query parameters / a POST body / an API key?
2. Does `data` ever contain more than one row at once, covering several
   departments in a single response?
3. Is the endpoint read-only, or does it also accept updates? This project
   treats it as 100% read-only regardless — it is never used to register
   visitors or generate tokens.
4. Does it require authentication? If so, credentials must be supplied via
   an environment variable and added to the request in
   `utils/external_api.py` — **never commit them to source control.**

## One URL, department-specific updates

Per the brief, there is exactly **one** external URL — `SQMS_EXTERNAL_API_URL`
in `config.py`, defaulting to the address above — used for all four
departments. There are no per-department API links.

The API's own `department` field is free text, and the brief's own sample
response (`"department": "Orthopedics"`) shows it can name a *service*
rather than one of the four parent departments. `utils/external_api.py`'s
`map_to_department_code()` resolves this:

1. First, an exact (case-insensitive) match against a department's own
   name (`departments.department_name`).
2. Otherwise, a keyword lookup against `Config.DEPARTMENT_API_KEYWORDS`
   (e.g. `"orthopedic"`, `"cardiology"`, `"dental"` → Hospital;
   `"certificate"`, `"public enquiry"` → Government Office, etc).

If a response row doesn't match any department by either method, that row
is simply skipped — it never overwrites anything.

## Update rules actually implemented

`sync_department_live()` is called right after a token is **called** or
**completed** in a department's own dashboard (`routes_staff.py`), and:

- Fetches the single external endpoint (cached for
  `Config.EXTERNAL_API_POLL_SECONDS` so staff actions in quick succession
  don't hammer the upstream API).
- Processes **every** row in `data` (one or many), maps each to a
  department as above, and **UPSERTs only that department's row** in the
  `department_live_status` table.
- Any department NOT represented (or not resolvable) in a given response
  keeps its previously stored NOW/NEXT values completely unchanged — there
  is no "reset the other three" behavior anywhere in this code path.
- A row with both `now` and `next` blank/null is skipped outright — stored
  values are never replaced with null/empty/invalid data.
- On any failure (network error, timeout, non-200, invalid JSON, missing
  `status: success`) the stored table is left untouched and the staff
  dashboard keeps showing the last valid value — it never breaks or blanks
  out.
- Every call (success or failure) is still logged to `api_logs` for
  diagnostics, even though there is no longer a staff-facing "IoT
  Monitoring" page (removed per the brief's requirement to keep the staff
  side free of hardware/IoT UI).

## Fallback when a department has no API value yet

Until a department's row is first confirmed via the external API
(`department_live_status.source = 'api'`), its displayed NOW/NEXT mirrors
the app's own live SQLite3 queue state (actual SERVING / next-WAITING
token) via `refresh_department_internal_fallback()`. Once a department has
a real API-sourced value, the API value takes over and the internal
fallback stops touching that department's row.

## Persistence

`department_live_status` is an ordinary SQLite3 table, so NOW/NEXT values
survive both page refreshes and full application restarts, per requirement
14 in the brief.

## Summary of the limitation, per the brief's own instruction

> "If the external API does not support a required operation, clearly
> explain the limitation and implement the appropriate functionality
> within the Flask and SQLite3 application instead."

Full queue management, token generation, and status tracking all live in
Flask + SQLite3 regardless of whether `aislyntech.com`'s endpoint is
reachable or covers all four departments. The external feed is purely an
optional NOW/NEXT enhancement layered on top.
