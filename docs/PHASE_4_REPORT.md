# UniTrack 2.0 — Phase 4 Implementation Report

**Phase:** Phase 4 — Active Database Systems, ECA Rules, Stored Functions, Temporal History, and Automated Audit Logging  
**Date:** 2026-12-20

---

## 1. Summary of Active Database Implementation

Phase 4 moves core audit, alerting, history, and issuance invariants directly into PostgreSQL (`database/migrations/004_phase4_active_database.sql`):

1. **Automated Audit Logging (`audit_logs` + `fn_audit_trigger`):**
   - Captures `INSERT`, `UPDATE` (changed fields only; skips no-op updates), and `DELETE` across 9 core tables (`inventory`, `uniform_products`, `uniform_variants`, `uniform_requests`, `employees`, `departments`, `uniform_policies`, `department_uniform_eligibility`, `users`).
   - Excludes `password` hashes from all JSONB snapshots.
   - Associates authenticated application users via transaction-local `app.actor_user_id` and `app.correlation_id` (set in SQLAlchemy `Session` `after_begin` hook in `app.py`), and attributes direct SQL edits to `source = 'DATABASE'` with `actor_database_role = current_user`.
   - Protected by `trg_audit_logs_immutable` (`BEFORE UPDATE OR DELETE`) so application operations cannot mutate or delete audit logs.
2. **Four PostgreSQL ECA Rules:**
   - **ECA Rule 1:** `inventory_alerts` (`LOW_STOCK` / `OUT_OF_STOCK` with partial unique index preventing duplicate active alerts, auto-resolving when stock rises above `reorder_level`, and recreating on new shortages).
   - **ECA Rule 2:** `request_status_history` + `notifications` on `uniform_requests` status changes (consolidated out of Python so zero duplicate history rows are written).
   - **ECA Rule 3:** `employee_status_history` on `employees` `INSERT` / `UPDATE OF employment_status` (consolidated out of Python).
   - **ECA Rule 4:** `uniform_policy_history` preserving prior policy versions on `uniform_policies` updates without altering historical entitlements.
3. **Stored Functions & Procedures (`SECURITY INVOKER`, `SET search_path = public, pg_temp`):**
   - `fn_get_variant_available_stock`, `fn_get_employee_entitlement_balance`, `fn_check_uniform_eligibility`, `fn_validate_request_transition`, `sp_adjust_inventory`, `sp_issue_uniform_request`.
   - Refactored `models/catalog_model.py`, `models/entitlement_model.py`, and `services/request_service.py` to call these routines as the single authoritative implementation.
4. **Temporal History & Reporting Views:**
   - `inventory_history` with half-open `[valid_from, valid_to)` intervals, single-current-row partial unique index, and overlap-prevention trigger.
   - 6 reporting views (`v_inventory_availability`, `v_low_stock_variants`, `v_department_uniform_demand`, `v_employee_entitlement_summary`, `v_request_status_summary`, `v_uniform_distribution_summary`).
5. **Web Interfaces:**
   - Admin Audit Trail (`/admin/audit-logs`), Supervisor Stock Alerts (`supervisor_dashboard.html`), Employee Notification Centre (`/staff/notifications` + navbar unread badge).

---

## 2. Production Migration Prerequisites & Limitations
- Live Supabase still holds the original 4-table schema. Before deploying to production, back up Supabase (`pg_dump`) and apply `001` → `002` → `003` → `004` in order.
- **Security Limitation:** Application-supplied `app.actor_user_id` is transaction-local and trusted from the authenticated Flask layer; it is not independently tamper-proof against a privileged PostgreSQL superuser/DBA running ad-hoc SQL.
- **Rollback Limitation:** `004_phase4_rollback.sql` drops Phase 4 tables (`audit_logs`, `inventory_alerts`, `notifications`, `inventory_history`, `uniform_policy_history`), triggers, routines, and views while preserving Phase 1–3 data. Any Phase 4 audit/temporal records created after installation will be removed on rollback.
