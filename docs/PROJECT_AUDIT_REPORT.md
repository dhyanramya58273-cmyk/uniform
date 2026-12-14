# UniTrack 2.0 — Phase 0 Project Audit Report

**Audit Date:** 2026-12-20  
**Scope:** Complete read-only audit of the existing Industrial Uniform Inventory and Distribution Management System before upgrading to UniTrack 2.0.  
**Stack:** Python 3.12, Flask 3.1.3, Flask-SQLAlchemy 3.1.1, SQLAlchemy 2.1.10, Psycopg 3 (`psycopg[binary]` 3.3.9), Jinja2, Vanilla HTML/CSS, Gunicorn 23.0.0, PostgreSQL (local & Supabase).

---

## 1. Executive Summary

The existing application has already completed an initial MySQL-to-PostgreSQL migration and Render deployment setup, including Werkzeug password hashing (`generate_password_hash` / `check_password_hash`), parameterized SQL via SQLAlchemy `text()`, `INSERT ... RETURNING id`, and row-level locking (`SELECT ... FOR UPDATE`) for uniform issuance.

However, the audit identified **20 concrete architectural, data-integrity, workflow, and security findings**—along with a **live Supabase connectivity outage** (`FATAL: (ENOTFOUND) tenant/user postgres.mrkdxdbcjdnaiisxazke not found`)—that must be addressed before UniTrack 2.0 can serve as a production-grade ADBMS project.

### Key Findings Summary

| Severity | Count | Highlights |
| :--- | :---: | :--- |
| **Critical** | 3 | Live Supabase DB unreachable (`ENOTFOUND tenant/user`); missing CSRF protection across all POST forms; `staff_controller.py` ignores dropdown `uniform_id` and inserts URL `uniform_id`. |
| **High** | 7 | `Active` vs `Available` status mismatch (`available_uniforms` always `0`); `uniform_name_exists()` blocks same uniform in multiple sizes; non-atomic request status transitions (`review`/`approve`/`reject`/`complete`); `uniform_history` table completely unused; missing `quantity=0` support in form validation; unvalidated `int()` casts causing 500 errors; unhardened session cookies & missing rate limiting. |
| **Medium** | 7 | Dashboard `active_requests` definition inconsistency; duplicate uniform requests unrestricted; hardcoded `SIZE_OPTIONS`/`CATEGORY_OPTIONS`; direct quantity edits unlogged; no `employee_id` format/verification; `app.py` random `SECRET_KEY` fallback across workers; `supervisor_requests.html` hides `Under Review` actions. |
| **Low** | 3 | Unused `controllers/dashboard_controller.py` & `static/css/dashboard.css`; unparameterized `LIMIT` f-string in `get_recent_uniform_requests()`; `{{ message|safe }}` pattern in auth templates. |

---

## 2. Detailed Audit of All 20 Known Weaknesses

### 1. Active vs Available Status Inconsistency
- **Severity:** High
- **Affected Files / Functions:**
  - `models/uniform_model.py`: `STATUS_OPTIONS = ["Active", "Inactive"]` (line 6)
  - `models/supervisor_model.py`: `get_supervisor_dashboard_stats()` (lines 15–17)
  - `models/staff_model.py`: `get_uniform_options_for_request()` (line 60), `validate_uniform_request_form()` (line 79)
  - `controllers/staff_controller.py`: `browse_uniforms()` (line 36), `request_uniform()` (line 52)
- **Supporting Evidence:**
  - Supervisors can only create/edit uniforms with status `'Active'` or `'Inactive'`.
  - `get_supervisor_dashboard_stats()` counts `WHERE status = 'Available' AND quantity > 0`, which evaluated to **`available_uniforms: 0`** despite **`total_uniforms: 5`** in our local PostgreSQL baseline test.
  - Meanwhile, `staff_model.py` and `staff_controller.py` accept `IN ('Active', 'Available')`.
- **Recommended Solution:** Standardize on `'Active'` and `'Inactive'` (or introduce a separate stock-availability indicator) across all queries, and enforce a `CHECK (status IN ('Active', 'Inactive'))` constraint in PostgreSQL.
- **Verification Procedure:** Add an `'Active'` uniform with `quantity > 0` and verify `get_supervisor_dashboard_stats()["available_uniforms"]` increments by 1.

### 2. Dashboard Count Accuracy
- **Severity:** Medium
- **Affected Files / Functions:**
  - `models/supervisor_model.py`: `get_supervisor_dashboard_stats()` (lines 13–29)
  - `models/staff_model.py`: `get_staff_dashboard_stats()` (lines 11–32), `get_current_uniform_request_status()` (lines 35–54)
- **Supporting Evidence:**
  - Supervisor `active_requests` uses `WHERE status != 'Rejected'`, which includes `'Completed'` requests.
  - Staff `active_requests` uses `WHERE status NOT IN ('Rejected', 'Completed')`.
  - Staff `get_current_uniform_request_status()` filters `IN ('Pending', 'Approved')`, omitting `'Under Review'` and `'Issued'`.
- **Recommended Solution:** Define a single canonical set of active request statuses (`Pending`, `Under Review`, `Approved`, `Issued`) and apply it consistently to both supervisor and staff dashboards.
- **Verification Procedure:** Create requests in each status and assert dashboard counts match expected totals.

### 3. Duplicate Uniform Requests
- **Severity:** Medium
- **Affected Files / Functions:**
  - `models/staff_model.py`: `validate_uniform_request_form()`, `insert_uniform_request()`
  - `database/schema.sql`: `uniform_requests` table
- **Supporting Evidence:** A staff member can submit unlimited simultaneous `'Pending'` requests for the exact same `uniform_id` (no application check and no partial unique index in PostgreSQL).
- **Recommended Solution:** Add a partial unique index `CREATE UNIQUE INDEX uq_active_user_uniform_request ON uniform_requests (user_id, uniform_id) WHERE status IN ('Pending', 'Under Review', 'Approved', 'Issued');` and handle the duplicate check gracefully in `staff_model.py`.
- **Verification Procedure:** Submit a second request for the same uniform while the first is `Pending` and verify it is rejected with a clear validation message.

### 4. Same Uniform Name with Different Sizes
- **Severity:** High
- **Affected Files / Functions:**
  - `models/uniform_model.py`: `validate_uniform_form()` (line 38), `uniform_name_exists()` (lines 43–50)
- **Supporting Evidence:**
  - PostgreSQL `uniforms` has `UNIQUE (uniform_name, size, category)`, which permits `"Safety Shirt"` in both `M` and `L`.
  - However, `uniform_name_exists()` runs `SELECT id FROM uniforms WHERE LOWER(uniform_name) = LOWER(:uniform_name)`, blocking any second size or category with the same name.
- **Recommended Solution:** In Phase 1, migrate to normalized `uniform_products`, `uniform_variants` (size/fit), and `inventory` tables; in the interim, uniqueness must be checked on `(LOWER(uniform_name), size, category)` rather than `uniform_name` alone.
- **Verification Procedure:** Add `"Industrial Shirt"` size `M` and `"Industrial Shirt"` size `L` and verify both succeed while duplicate `(name, size, category)` fails.

### 5. Hardcoded Size and Category Options
- **Severity:** Medium
- **Affected Files / Functions:**
  - `models/uniform_model.py`: `SIZE_OPTIONS = ["S", "M", "L", "XL"]` (line 4), `CATEGORY_OPTIONS = ["Shirt", "Trousers", "Jacket", "Safety Gear", "Other"]` (line 5)
- **Supporting Evidence:** Sizes and categories are hardcoded Python lists, preventing category-specific sizing (e.g., trouser waist 26–48, footwear 4–14, gloves, helmets) or supervisor-configurable custom sizes.
- **Recommended Solution:** Introduce database-backed `categories` and `sizes` (or `category_size_templates`) tables in Phase 1 with management CRUD routes.
- **Verification Procedure:** Add a custom size via the management UI and verify it appears for that category during variant creation.

### 6. Request Form Validation Against the Actual Selected Uniform
- **Severity:** Critical
- **Affected Files / Functions:**
  - `controllers/staff_controller.py`: `request_uniform(uniform_id)` (lines 48–76)
  - `models/staff_model.py`: `validate_uniform_request_form()` (lines 70–84)
  - `templates/staff_request_uniform.html` (line 10)
- **Supporting Evidence:**
  - `validate_uniform_request_form(request.form)` validates `request.form.get("uniform_id")`.
  - Line 67 of `staff_controller.py` then calls `insert_uniform_request(session["user_id"], uniform_id, request.form["request_reason"])` using the **URL path parameter `uniform_id`**, ignoring any changed dropdown selection in `request.form["uniform_id"]`.
  - Furthermore, `int(uniform_id)` in `validate_uniform_request_form` (line 80) has no `try/except ValueError`, causing a `500` error on non-numeric input.
- **Recommended Solution:** Parse `selected_id` from `request.form.get("uniform_id")` safely with `try/except (TypeError, ValueError)`, validate that exact ID, and pass `selected_id` to `insert_uniform_request()`.
- **Verification Procedure:** Open `/staff/uniforms/1/request`, select uniform `2` in the dropdown, submit, and verify `uniform_requests.uniform_id = 2`.

### 7. Zero-Stock Uniform Availability
- **Severity:** High
- **Affected Files / Functions:**
  - `models/uniform_model.py`: `validate_uniform_form()` (lines 28–29)
- **Supporting Evidence:** `if quantity_number < 1: return False, "Quantity must be at least 1."` prevents supervisors from creating or editing an out-of-stock (`quantity = 0`) uniform, even though PostgreSQL `CHECK (quantity >= 0)` allows `0` and issuance can reduce stock to `0`.
- **Recommended Solution:** Allow `quantity_number >= 0` in `validate_uniform_form()` and ensure staff request queries continue filtering `quantity > 0`.
- **Verification Procedure:** Edit an existing uniform to `quantity = 0`, verify save succeeds, and verify it is not requestable by staff.

### 8. Negative Stock Prevention
- **Severity:** Low (Database & Issuance Protected; Edit Form Validated)
- **Affected Files / Functions:**
  - `database/schema.sql`: `quantity INTEGER NOT NULL CHECK (quantity >= 0)`
  - `models/supervisor_model.py`: `issue_uniform_request()` (`WHERE id = :uniform_id AND quantity > 0`)
- **Supporting Evidence:** Both the PostgreSQL `CHECK (quantity >= 0)` constraint and the atomic `UPDATE uniforms SET quantity = quantity - 1 WHERE id = :uniform_id AND quantity > 0` guard against negative stock.
- **Recommended Solution:** Preserve both guards when migrating to the `inventory` table in Phase 1, and support requested `quantity > 1` with `quantity >= :requested_qty`.
- **Verification Procedure:** Attempt to issue when `quantity = 0` and verify PostgreSQL and the app reject the issuance with stock remaining `0`.

### 9. Uniform Request Status Transition Rules
- **Severity:** High
- **Affected Files / Functions:**
  - `models/supervisor_model.py`: `review_uniform_request()`, `approve_uniform_request()`, `reject_uniform_request()`, `complete_uniform_request()`
  - `templates/supervisor_requests.html` (line 9)
- **Supporting Evidence:**
  - `supervisor_requests.html` only renders Approve/Reject buttons when `item.is_pending` (`status == 'Pending'`), so requests in `'Under Review'` have no Approve/Reject actions in the UI, and there is no Review button in the template.
  - Status transitions are not enforced at the database level (no `CHECK` constraint or transition trigger).
- **Recommended Solution:** Enforce a PostgreSQL `CHECK` constraint on valid statuses, expose `'Under Review'` actions cleanly in the UI, and enforce valid state transitions in both SQL (`WHERE status = ...`) and a database trigger/function.
- **Verification Procedure:** Attempt invalid transitions (e.g., `Rejected -> Approved`, `Pending -> Issued`) and verify rejection.

### 10. Concurrent Request Approval and Rejection
- **Severity:** High
- **Affected Files / Functions:**
  - `models/supervisor_model.py`: `review_uniform_request()` (lines 100–109), `approve_uniform_request()` (lines 112–121), `reject_uniform_request()` (lines 124–133), `complete_uniform_request()` (lines 185–194)
- **Supporting Evidence:** These functions read the request without `FOR UPDATE` and execute `UPDATE uniform_requests SET status=... WHERE id=:id` without checking `status` in the `WHERE` clause, allowing lost updates under concurrent supervisor actions.
- **Recommended Solution:** Lock the row with `SELECT ... FOR UPDATE` inside a single transaction and include `AND status IN (...)` in the `UPDATE ... WHERE` clause, checking `rowcount == 1`.
- **Verification Procedure:** Simulate two concurrent `approve` and `reject` POSTs on the same request and verify only one succeeds.

### 11. Concurrent Uniform Issuance
- **Severity:** Low (Already Mitigated in Phase 1 Migration)
- **Affected Files / Functions:**
  - `models/supervisor_model.py`: `issue_uniform_request()` (lines 165–227)
- **Supporting Evidence:** Uses `SELECT ... FOR UPDATE` on `uniform_requests` and `uniforms`, checks `rowcount == 1` on both updates, and commits atomically.
- **Recommended Solution:** Extend this pattern in Phase 1 to also insert into the audit/distribution history table in the same transaction.
- **Verification Procedure:** Run concurrent `issue` calls on the same `Approved` request with `quantity = 1` and verify only one succeeds.

### 12. Atomic Stock Deduction and Request Updates
- **Severity:** Low (Already Mitigated in Phase 1 Migration)
- **Affected Files / Functions:**
  - `models/supervisor_model.py`: `issue_uniform_request()`
- **Supporting Evidence:** Both `UPDATE uniform_requests` and `UPDATE uniforms` execute in a single SQLAlchemy session transaction with rollback on error.
- **Recommended Solution:** Keep atomic transaction boundary and add `uniform_history` / `inventory_movements` insert inside the same transaction.
- **Verification Procedure:** Force an error after `UPDATE uniform_requests` and verify `uniforms.quantity` and `uniform_requests.status` both roll back.

### 13. Unrecorded Direct Inventory Quantity Modifications
- **Severity:** Medium
- **Affected Files / Functions:**
  - `models/uniform_model.py`: `update_uniform_record()` (lines 118–130)
  - `controllers/supervisor_controller.py`: `edit_uniform()` (lines 80–114)
- **Supporting Evidence:** `update_uniform_record()` overwrites `quantity` directly without recording who changed it, previous/new quantity, or reason.
- **Recommended Solution:** Add an `inventory_transactions` / `stock_adjustments` audit table (and trigger or transactional insert) logging `delta`, `reason`, `performed_by`, and `created_at` on every stock change.
- **Verification Procedure:** Edit a uniform's quantity and verify a corresponding adjustment row is created.

### 14. Missing or Unused Distribution History
- **Severity:** High
- **Affected Files / Functions:**
  - `database/schema.sql`: `uniform_history` table
  - `models/supervisor_model.py`: `get_supervisor_request_history()` (lines 197–224)
  - `models/staff_model.py`: `get_staff_request_history()` (lines 126–152)
- **Supporting Evidence:** `uniform_history` exists in the database (0 rows) and is never read from or written to anywhere in `models/` or `controllers/`. History pages query `uniform_requests` directly, losing `processed_date` and per-transition audit trails.
- **Recommended Solution:** Either populate `uniform_history` atomically (via trigger or service transaction) on every workflow state change (`Under Review`, `Approved`, `Rejected`, `Issued`, `Completed`) with `request_id`, `actor_id`, `notes`, and timestamps, or replace it with a proper `request_status_history` / `distribution_events` table.
- **Verification Procedure:** Process a request end-to-end and verify `uniform_history` contains timestamped audit records.

### 15. Employee Identity Verification
- **Severity:** Medium
- **Affected Files / Functions:**
  - `models/user_model.py`: `validate_registration_form()` (lines 6–25)
  - `controllers/auth_controller.py`: `register()` (lines 8–54)
- **Supporting Evidence:** Registration accepts any non-empty string for `employee_id` without format validation, department/roster verification, or supervisor approval.
- **Recommended Solution:** Enforce an `employee_id` format pattern (e.g., `EMP-XXXX`) and/or validate against an authorized employee roster or supervisor-approval flag.
- **Verification Procedure:** Submit an invalid `employee_id` and verify registration returns `400`.

### 16. Password Hashing and Login Security
- **Severity:** Medium (Hashing Fixed; Brute-Force / Policy Gaps Remain)
- **Affected Files / Functions:**
  - `controllers/auth_controller.py`: `register()` (line 39)
  - `models/user_model.py`: `authenticate_user()` (line 39)
- **Supporting Evidence:** Passwords are now hashed with Werkzeug `generate_password_hash()` and verified with `check_password_hash()`. However, there is no login rate limiting, no account lockout, and no password complexity check beyond `len(password) >= 8`.
- **Recommended Solution:** Add login rate limiting / failed-attempt tracking and configurable password complexity rules.
- **Verification Procedure:** Exceed failed login threshold and verify `429` / temporary lockout response.

### 17. Role Isolation and Unauthorized Record Access
- **Severity:** Medium
- **Affected Files / Functions:**
  - `controllers/auth_helpers.py`: `supervisor_required()`, `staff_required()`
  - `controllers/staff_controller.py`, `controllers/supervisor_controller.py`
- **Supporting Evidence:** Route decorators enforce role separation (`Store Supervisor` vs `Staff Member`), and staff queries scope by `session["user_id"]`. However, there is no audit log of unauthorized access attempts and no ownership check on `/staff/uniforms/<id>/request` beyond availability.
- **Recommended Solution:** Keep strict `session["user_id"]` scoping on all staff endpoints, add explicit `403` responses/logging for cross-role access attempts, and enable RLS policies if Supabase Data API is ever exposed.
- **Verification Procedure:** Attempt supervisor POST routes with a staff session cookie and verify access is denied.

### 18. CSRF Protection
- **Severity:** Critical
- **Affected Files / Functions:**
  - `app.py`
  - All `POST` routes in `controllers/auth_controller.py`, `controllers/staff_controller.py`, `controllers/supervisor_controller.py`
  - All `<form method="post">` in `templates/*.html`
- **Supporting Evidence:** `Flask-WTF` is not installed in `requirements.txt`, and no CSRF token is generated or validated on any `POST` form (login, register, add/edit/delete uniform, request uniform, approve/reject/issue/complete).
- **Recommended Solution:** Integrate `Flask-WTF` `CSRFProtect(app)` and include `<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">` in every POST form.
- **Verification Procedure:** Submit a POST request without `csrf_token` and verify Flask returns `400 Bad Request`.

### 19. Form Validation and SQL Injection Protection
- **Severity:** High
- **Affected Files / Functions:**
  - `models/uniform_model.py`, `models/staff_model.py`, `models/supervisor_model.py`
- **Supporting Evidence:**
  - SQL queries use SQLAlchemy `text()` with named `:param` bindings, protecting against SQL injection.
  - However, `int(uniform_id)` in `validate_uniform_request_form()` (`models/staff_model.py:80`) and `date_filter` in `get_supervisor_request_history()` / `get_staff_request_history()` lack format/type validation, causing `500` errors on malformed input (e.g., invalid date string `2026-99-99` raises PostgreSQL `DataError`).
- **Recommended Solution:** Validate all integer IDs and `YYYY-MM-DD` date filters before executing SQL queries, returning `400` or user-friendly flash errors.
- **Verification Procedure:** Submit `date=invalid` to `/supervisor/history` and `uniform_id=abc` to `/staff/uniforms/1/request` and verify graceful handling without `500`.

### 20. Database Connection Errors and Exception Handling
- **Severity:** Critical
- **Affected Files / Functions:**
  - `controllers/db_controller.py`: `/test-db` (sanitized)
  - `controllers/staff_controller.py`, `controllers/supervisor_controller.py`, `models/db_helpers.py`
- **Supporting Evidence:**
  - `/test-db` catches exceptions and returns `500` without leaking credentials.
  - However, **none** of the staff or supervisor routes catch `SQLAlchemyError` / `OperationalError`—when Supabase is unreachable (as observed during this audit), `/login`, `/staff/*`, and `/supervisor/*` raise unhandled exceptions (`500`).
  - Additionally, the live Supabase database is currently unreachable (`FATAL: (ENOTFOUND) tenant/user postgres.mrkdxdbcjdnaiisxazke not found`).
- **Recommended Solution:** Restore/verify the Supabase database connection, add a global `@app.errorhandler(SQLAlchemyError)` handler, and ensure `db.session.rollback()` runs on all failed requests.
- **Verification Procedure:** Simulate a DB outage and verify `/login` and `/supervisor/dashboard` return a clean error page instead of an unhandled traceback.

---

## 3. Unused, Duplicate, or Obsolete Files
- `controllers/dashboard_controller.py`: Defines `dashboard_bp` with zero routes (registered in `app.py`).
- `static/css/dashboard.css`: Legacy/unused stylesheet (not referenced by any template).
- `static/images/.gitkeep` and `static/js/.gitkeep`: Empty placeholder directories.
