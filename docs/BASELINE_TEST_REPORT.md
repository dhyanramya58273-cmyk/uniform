# UniTrack 2.0 — Baseline Test Report

**Test Date:** 2026-12-20  
**Policy:** Strict non-mutating baseline (no production or local records created, modified, or deleted during Phase 0).

---

## 1. Test Environment Status

| Target | Reachable | Notes |
| :--- | :---: | :--- |
| **Live Render App** (`https://uniform-1khq.onrender.com`) | **Partial** | `/login` returns `200`; `/test-db` returns `500 {"message":"Database Connection Failed","status":"error"}`. |
| **Live Supabase DB** (`aws-0-eu-west-1.pooler.supabase.com:5432`) | **No** | `psycopg.OperationalError: FATAL: (ENOTFOUND) tenant/user postgres.mrkdxdbcjdnaiisxazke not found`. |
| **Supabase REST API** (`https://mrkdxdbcjdnaiisxazke.supabase.co/rest/v1/`) | **No** | `ConnectionError` |
| **Local PostgreSQL** (`localhost:5001/uniform_distribution`) | **Yes** | `SELECT 1` succeeded. Existing rows: `users=4`, `uniforms=5`, `uniform_requests=2`, `uniform_history=0`. |

---

## 2. Executed Baseline Checks & Actual Results

### A. Live Render Deployment Checks
| Check | Command / Endpoint | Actual Result | Status |
| :--- | :--- | :--- | :---: |
| Render Web App Login Page | `GET https://uniform-1khq.onrender.com/login` | `200 OK` | **PASS** |
| Render DB Health Check | `GET https://uniform-1khq.onrender.com/test-db` | `500 {"message":"Database Connection Failed","status":"error"}` | **FAIL (Supabase unreachable)** |

### B. Local Flask App (Non-Mutating Read-Only Checks Against Local PostgreSQL)
Executed with `DATABASE_URL=""` in-process so `app.py` connected to `localhost:5001/uniform_distribution`:

| Check | Route / Function | Actual Result | Status |
| :--- | :--- | :--- | :---: |
| Root redirect | `GET /` | `302 -> /login` | **PASS** |
| Login page render | `GET /login` | `200 OK` | **PASS** |
| Register page render | `GET /register` | `200 OK` | **PASS** |
| Local DB connectivity | `GET /test-db` | `200 {"message":"Database Connected","status":"success"}` | **PASS** |
| Supervisor route auth guard | `GET /supervisor/dashboard` (unauth) | `302 -> /login` | **PASS** |
| Staff route auth guard | `GET /staff/dashboard` (unauth) | `302 -> /login` | **PASS** |
| Supervisor dashboard stats | `get_supervisor_dashboard_stats()` | `{'total_uniforms': 5, 'available_uniforms': 0, 'pending_requests': 0, 'active_requests': 1}` | **CONFIRMED BUG (#1/#2)**: `available_uniforms` is `0` despite `5` uniforms in DB |
| Zero-stock form validation | `validate_uniform_form(..., quantity="0")` | `(False, "Quantity must be at least 1.")` | **CONFIRMED BUG (#7)**: `quantity=0` rejected |

### C. Existing Automated Test Suite
- **Result:** **None exists** in the repository (no `tests/` directory, no `pytest` suite).

### D. Mutating Workflow Tests (Registration, Request, Approve, Issue, Complete)
- **Status:** **Not executed in Phase 0** per mandatory restriction (*"Do not create, modify or delete real production records merely for testing"* and no separate test database is currently provisioned). These will be executed against an isolated test database in Phase 1.
