# UniTrack 2.0 — Unified Administrator Workspace Report

## 1. Overview

UniTrack 2.0 now supports an **Administrator-Only Demonstration Mode** (`DEMO_MODE=true` by default at runtime; configurable via environment variable) with a unified workspace switcher across **Administrator**, **Store Supervisor**, and **Employee** workspaces—without weakening RBAC, password hashing, or audit attribution.

---

## 2. Authentication & Security Architecture

- **Configurable Demonstration Mode (`DEMO_MODE`):**
  - When `DEMO_MODE=true`, public registration (`/register`) and direct Staff/Supervisor logins (`/login`) return HTTP `403` with an explanatory message.
  - Existing Staff and Supervisor accounts, password hashes, and RBAC rules remain intact in PostgreSQL and can be re-enabled at any time by setting `DEMO_MODE=false`.
- **Authenticated Identity Preservation:**
  - `session["user_id"]` always stores the authenticated Administrator's `users.id` and is **never** overwritten when switching to Employee or Supervisor workspaces.
  - Every SQLAlchemy transaction sets transaction-local PostgreSQL settings (`app.actor_user_id`, `app.correlation_id`, `app.effective_workspace`, `app.on_behalf_of_user_id`).
- **Server-Side Workspace & Employee Validation:**
  - `POST /workspace/switch` and `POST /workspace/select-employee` are `@admin_required` and CSRF-protected.
  - Selecting an inactive, suspended, or nonexistent employee is rejected with HTTP `400`.
  - Requests in the Employee workspace resolve the target employee via request-scoped `acting_employee_id` / `?emp_uid=` (falling back to `session["demo_employee_user_id"]`), preventing cross-tab identity collisions.
  - Switching workspaces never bypasses department eligibility, entitlement balances, stock reservation locks, or inactive-account checks.

---

## 3. Database Migration (`006_unified_workspace_audit.sql`)

To distinguish the acting Administrator from the effective workspace and the employee on whose behalf an operation was performed, created:
- [006_unified_workspace_audit.sql](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/database/migrations/006_unified_workspace_audit.sql)
- [006_unified_workspace_audit_rollback.sql](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/database/migrations/006_unified_workspace_audit_rollback.sql)

### Changes in Migration 006
- Adds `effective_workspace VARCHAR(40)` and `on_behalf_of_user_id INTEGER REFERENCES users(id)` to `audit_logs`, with supporting indexes (`idx_audit_logs_workspace`, `idx_audit_logs_on_behalf`).
- Adds `public.fn_on_behalf_of_user_id()` and updates `public.fn_audit_trigger()` to record `app.effective_workspace` and `app.on_behalf_of_user_id` automatically on every audited `INSERT`, `UPDATE`, and `DELETE`.
- `models/audit_model.py` gracefully handles both pre-006 and post-006 schemas while awaiting approval to apply `006_unified_workspace_audit.sql` to live Supabase.

---

## 4. Modified & Created Files

- [app.py](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/app.py) — `DEMO_MODE` config, PG workspace/on-behalf-of context, unified header context processor.
- [controllers/auth_helpers.py](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/controllers/auth_helpers.py) — `@supervisor_required` and `@staff_required` unified workspace support, active employee validation, `get_effective_employee_user_id()`.
- [controllers/auth_controller.py](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/controllers/auth_controller.py) — `DEMO_MODE` enforcement on `/login` & `/register`; `/workspace/switch` and `/workspace/select-employee` routes.
- [controllers/staff_controller.py](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/controllers/staff_controller.py) — Uses `get_effective_employee_user_id()` across all employee endpoints.
- [models/audit_model.py](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/models/audit_model.py) — Queries `effective_workspace` and `on_behalf_of_user_id` when present.
- [templates/_workspace_header.html](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/templates/_workspace_header.html) — Unified navy/teal workspace switcher, active employee selector, Return to Administrator button, and Logout.
- [templates/admin_base.html](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/templates/admin_base.html), [templates/supervisor_base.html](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/templates/supervisor_base.html), [templates/staff_base.html](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/templates/staff_base.html) — Include `_workspace_header.html`.
- [templates/login.html](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/templates/login.html) — Hides public registration link and displays demonstration mode notice when `demo_mode` is active.
- [templates/admin_audit_logs.html](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/templates/admin_audit_logs.html) — Displays `Workspace / On Behalf Of` column.
- [.env.example](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/.env.example) — Documents `DEMO_MODE=true`.
- [tests/test_unified_workspace.py](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/tests/test_unified_workspace.py) — Automated acceptance tests for unified workspace, demo mode, audit attribution, cross-tab isolation, and 14-step end-to-end flow.

---

## 5. Test Results

Executed against the isolated `uniform_distribution_test` database (with migrations `001`–`006` applied):
- `tests/test_unified_workspace.py`: **2 passed** (`test_01_demo_mode_auth_and_unauthenticated_rejection`, `test_02_workspace_switching_validation_and_end_to_end_demo`).
- Full regression suite (`test_phase1_acceptance.py` through `test_phase5_acceptance.py` + `test_unified_workspace.py`): **43 passed, 0 failed, 0 skipped**.
