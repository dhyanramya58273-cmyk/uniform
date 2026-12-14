# UniTrack 2.0 — Phase 1 Implementation Plan

**Goal:** Upgrade the audited Flask + PostgreSQL system into a secure, normalized, ADBMS-grade Uniform Inventory and Distribution Management System without redesigning the frontend or breaking existing records.

---

## 1. Prerequisites (Before Writing Phase 1 Code)
1. **Restore / Verify Supabase PostgreSQL:** Confirm why project `mrkdxdbcjdnaiisxazke` returns `ENOTFOUND tenant/user` (resume if paused, or provision a new Supabase project and update `DATABASE_URL` in Render and local `.env`).
2. **Provision Isolated Test Database:** Create a dedicated local test database (`uniform_distribution_test`) so automated `pytest` runs never touch production or development records.

---

## 2. Phase 1 Workstreams (Ordered by Dependency)

### Workstream A: Database Schema Normalization & ADBMS Integrity (`database/migrations/001_unitrack_v2.sql`)
1. **Category & Size Architecture:**
   - Create `uniform_categories` (`id`, `name`, `size_type`, `is_active`).
   - Create `uniform_sizes` (`id`, `category_id`, `size_label`, `waist_inches`, `inseam_inches`, `sort_order`, `is_custom`, `is_active`).
   - Seed category-specific sizes:
     - **Shirts & Jackets:** `XS, S, M, L, XL, 2XL, 3XL, 4XL, 5XL`
     - **Trousers:** Waist `26`–`48` inches (with optional inseam)
     - **Safety Shoes:** UK/India `4`–`14`
     - **Gloves:** `XS`–`2XL`
     - **Helmets:** `Adjustable` + custom fixed sizes
2. **Product / Variant / Inventory Split (Non-Destructive Migration):**
   - Create `uniform_products`, `uniform_variants`, `inventory` (`quantity_on_hand >= 0`), and `inventory_transactions`.
   - Backfill from existing `uniforms` rows preserving `legacy_uniform_id`, then link `uniform_requests.variant_id` to `uniform_variants(id)` without losing existing `uniform_requests` rows.
3. **Constraints, Indexes & Triggers:**
   - Enforce `CHECK` constraints on `uniform_requests.status` (`Pending`, `Under Review`, `Approved`, `Rejected`, `Issued`, `Completed`) and `users.role` (`Store Supervisor`, `Staff Member`).
   - Add partial unique index on `uniform_requests(user_id, variant_id)` where status is active (`Pending`, `Under Review`, `Approved`, `Issued`) to prevent duplicate requests.
   - Add FK indexes on `uniform_requests(user_id, variant_id, status)` and `inventory_transactions(variant_id, created_at)`.
   - Populate `uniform_history` (or `request_status_history`) automatically via PostgreSQL trigger or transactional service layer on every status transition.
   - Revoke `anon`/`authenticated` PostgREST privileges on `public` tables (or enable strict RLS) on Supabase.

### Workstream B: Critical Bug & Concurrency Fixes (`models/`, `controllers/`)
1. **Fix `staff_controller.py:request_uniform()`:** Use validated `request.form["uniform_id"]` instead of URL `uniform_id`, and safely parse integers.
2. **Standardize Statuses & Dashboard Counts:** Replace `'Available'` with `'Active'` in `get_supervisor_dashboard_stats()`; align `active_requests` across supervisor and staff dashboards; include `'Under Review'` and `'Issued'` in staff current request status.
3. **Allow Multiple Sizes & Zero Stock:** Remove `uniform_name_exists()` single-name block (enforce uniqueness on `(product_id, size_id)`); allow `quantity >= 0` in uniform forms.
4. **Atomic Concurrency Control Everywhere:** Add `SELECT ... FOR UPDATE` + `WHERE status IN (...)` + `rowcount == 1` checks to `review_uniform_request()`, `approve_uniform_request()`, `reject_uniform_request()`, and `complete_uniform_request()`.
5. **Audit Trail for Direct Stock Edits:** Record `inventory_transactions` whenever a supervisor adjusts stock.
6. **Input Validation & DB Error Handling:** Validate `YYYY-MM-DD` date filters and integer IDs; add global `@app.errorhandler(SQLAlchemyError)` and proper `/login` DB error handling.

### Workstream C: Security Hardening (`app.py`, `requirements.txt`, `templates/`)
1. Add `Flask-WTF` `CSRFProtect(app)` and `{{ csrf_token() }}` hidden inputs to all POST forms.
2. Configure `SESSION_COOKIE_HTTPONLY=True`, `SESSION_COOKIE_SAMESITE="Lax"`, `SESSION_COOKIE_SECURE` in production, and require `SECRET_KEY` in production.
3. Add `Flask-Limiter` rate limiting on `/login` and `/register`.
4. Enforce `employee_id` format validation and remove `|safe` from flash message rendering.
5. Remove unused `controllers/dashboard_controller.py` and `static/css/dashboard.css`.

### Workstream D: Automated Test Suite (`tests/`)
1. Build a `pytest` suite running against `uniform_distribution_test` covering:
   - Auth, CSRF rejection, rate limiting, role isolation
   - Category-specific sizes & custom size creation
   - Request submission with dropdown override, duplicate request prevention, zero-stock guard
   - Concurrent approve/reject and concurrent issue atomicity
   - Inventory transaction logging and `uniform_history` audit trail
