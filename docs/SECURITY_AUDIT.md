# UniTrack 2.0 — Security Audit

**Audit Date:** 2026-12-20  
**Scope:** Application security, authentication, authorization, session management, CSRF, input validation, SQL injection, and Supabase/Render secret handling.

---

## 1. Credential & Secret Exposure Check
- **Result:** Clean in tracked repository files (`git ls-files` contains no `.env`, `__pycache__`, or virtual environments; `git grep` found zero hardcoded passwords or API keys).
- **Frontend Exposure:** Templates and static assets (`templates/`, `static/`) contain zero `DATABASE_URL`, `POSTGRES_PASSWORD`, `SECRET_KEY`, or `SUPABASE_PUBLISHABLE_KEY` references.
- **Error Sanitization (`controllers/db_controller.py`):** `/test-db` catches exceptions and returns `{"status": "error", "message": "Database Connection Failed"}` without exposing connection strings.

---

## 2. Security Findings

### SEC-01: Missing CSRF Protection on All POST Endpoints
- **Severity:** Critical
- **Affected Files / Functions:** `app.py`; all `POST` routes in `controllers/auth_controller.py`, `controllers/staff_controller.py`, `controllers/supervisor_controller.py`; all `<form method="post">` in `templates/*.html`.
- **Supporting Evidence:** `Flask-WTF` is absent from `requirements.txt`. Zero forms include a `csrf_token` field. An attacker can forge `POST /supervisor/requests/<id>/approve`, `POST /supervisor/uniform-processing/<id>/issue`, or `POST /supervisor/uniforms/<id>/delete` if a logged-in supervisor visits a malicious page.
- **Recommended Solution:** Add `Flask-WTF`, initialize `CSRFProtect(app)` in `create_app()`, and include `<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">` in every POST form.
- **Verification Procedure:** Send a `POST` request without `csrf_token` and verify a `400 Bad Request` response.

### SEC-02: Unhandled Database Exceptions & Missing Global Error Handler
- **Severity:** Critical
- **Affected Files / Functions:** `controllers/auth_controller.py`, `controllers/staff_controller.py`, `controllers/supervisor_controller.py`
- **Supporting Evidence:** Only `/register` and `/test-db` wrap DB calls in `try/except`. When Supabase is unreachable (observed during this audit), `/login` catches `Exception` and flashes `"Invalid email or password."` (misleading UX), while `/staff/*` and `/supervisor/*` raise unhandled `OperationalError` (`500`).
- **Recommended Solution:** Register `@app.errorhandler(SQLAlchemyError)` to roll back `db.session` and render a clean `503` error page; distinguish DB outages from invalid credentials in `/login`.
- **Verification Procedure:** Simulate a DB outage and verify `/login` and `/supervisor/dashboard` return `503` without tracebacks or misleading auth errors.

### SEC-03: Ephemeral `SECRET_KEY` Fallback & Missing Session Cookie Hardening
- **Severity:** High
- **Affected Files / Functions:** `app.py` (line 44)
- **Supporting Evidence:**
  - `app.config["SECRET_KEY"] = os.getenv("SECRET_KEY") or secrets.token_hex(32)` generates a new key per process if `SECRET_KEY` is missing, breaking sessions across restarts/workers.
  - `SESSION_COOKIE_HTTPONLY`, `SESSION_COOKIE_SAMESITE`, and `SESSION_COOKIE_SECURE` are not explicitly configured.
- **Recommended Solution:** Require `SECRET_KEY` in production (`FLASK_ENV=production`), set `SESSION_COOKIE_HTTPONLY=True`, `SESSION_COOKIE_SAMESITE="Lax"`, and `SESSION_COOKIE_SECURE=True` when `RENDER` or HTTPS is enabled.
- **Verification Procedure:** Inspect `Set-Cookie` header on `/login` response for `HttpOnly; SameSite=Lax` (and `Secure` in production).

### SEC-04: Missing Rate Limiting & Account Lockout on `/login` and `/register`
- **Severity:** High
- **Affected Files / Functions:** `controllers/auth_controller.py`
- **Supporting Evidence:** Unlimited brute-force login attempts and automated account registrations are permitted.
- **Recommended Solution:** Add `Flask-Limiter` (e.g., 5–10 login attempts per minute per IP/email) and log failed login attempts.
- **Verification Procedure:** Send 15 rapid invalid `POST /login` requests and verify `429 Too Many Requests`.

### SEC-05: Unvalidated Integer & Date Inputs Causing 500 Errors (SQLi Protected)
- **Severity:** High
- **Affected Files / Functions:** `models/staff_model.py:80` (`int(uniform_id)`), `models/supervisor_model.py:205` (`date_filter`), `models/staff_model.py:134` (`date_filter`)
- **Supporting Evidence:** All SQL queries use SQLAlchemy `text()` with named `:param` bindings, preventing SQL injection. However, unvalidated `int()` casts and unvalidated `date` strings raise unhandled `ValueError` or PostgreSQL `DataError` (`500`).
- **Recommended Solution:** Validate integer IDs with `try/except (TypeError, ValueError)` and validate `YYYY-MM-DD` date filters with `datetime.date.fromisoformat()` before querying.
- **Verification Procedure:** Submit `uniform_id=abc` and `date=not-a-date` and verify `400` / flash error without `500`.

### SEC-06: Supabase RLS Disabled / Unverified on `public` Schema
- **Severity:** High (if PostgREST API is exposed with `SUPABASE_PUBLISHABLE_KEY`)
- **Affected Files / Functions:** Supabase `public` schema (`users`, `uniforms`, `uniform_requests`, `uniform_history`)
- **Supporting Evidence:** Local PostgreSQL shows `relrowsecurity = False` on all 4 tables, and `database/schema.sql` has no `ENABLE ROW LEVEL SECURITY` or `REVOKE ALL ON ... FROM anon, authenticated`. Because `.env` contains a Supabase publishable key, anyone with that key could query `public` tables via PostgREST unless RLS is enabled or `anon`/`authenticated` grants are revoked.
- **Recommended Solution:** Once Supabase is restored, revoke `anon` and `authenticated` table privileges on `public` tables (since Flask connects as `postgres` via SQLAlchemy) or enable strict RLS policies.
- **Verification Procedure:** Query `/rest/v1/users` with the `apikey` header and verify `401`/`403` or `[]` (no user rows/password hashes exposed).

### SEC-07: `{{ message|safe }}` in Auth Templates & Weak Employee ID Validation
- **Severity:** Medium
- **Affected Files / Functions:** `templates/login.html:14`, `templates/register.html:14`, `models/user_model.py:23-24`
- **Supporting Evidence:** `|safe` renders HTML in flash messages (currently static strings, but dangerous if user input is ever included). `employee_id` only checks non-empty string.
- **Recommended Solution:** Remove `|safe` (use standard Jinja auto-escaping and structured links) and enforce an `employee_id` regex pattern.
- **Verification Procedure:** Attempt XSS payload in flash/input fields and verify HTML escaping; submit invalid `employee_id` and verify `400`.
