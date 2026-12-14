# UniTrack 2.0 — Phase 5 Implementation Report

**Phase:** Phase 5 — Stock Reservation, Inventory Concurrency, and Intelligent Reorder Management  
**Date:** 2026-12-20

---

## 1. Summary of Implemented Features

1. **Versioned Migration (`database/migrations/005_phase5_stock_reservation.sql` & `005_phase5_rollback.sql`):**
   - Added `stock_reservations` (`Active`, `Consumed`, `Released`, `Expired`) with partial unique indexes `uq_stock_reservations_active_request` and `uq_stock_reservations_consumed_request`.
   - Extended `inventory` with configurable reorder settings (`lead_time_days`, `safety_stock`, `lookback_days`, `target_stock_level`).
   - Extended `inventory_transactions` with `reservation_id`, `reserved_delta`, `reserved_before`, `reserved_after`, `idempotency_key`, and immutability trigger `trg_inventory_transactions_immutable`.
   - Added `Expired` request status, updated `fn_validate_request_transition` and `fn_eca_request_status_history_and_notify`.
   - Added `sp_approve_and_reserve_request`, `sp_release_stock_reservation`, `sp_expire_stock_reservation`, and updated `sp_issue_uniform_request`.
   - Added reporting views `v_active_reservations` and `v_reserved_stock_by_department`.
2. **Services & CLI:**
   - `services/reservation_service.py` — Reservation listing, explicit release, and batch expiration (`FOR UPDATE SKIP LOCKED`).
   - `services/reorder_service.py` — Deterministic reorder point calculation using verified `ISSUE` transactions.
   - `services/reconciliation_service.py` — 8-point read-only integrity reconciliation + legacy approved-request report.
   - `manage_reservations.py` — CLI for `expire [--dry-run]`, `reconcile`, and `legacy-report`.
3. **Web Interfaces:**
   - Supervisor Inventory Control Centre (`/supervisor/uniforms`) with Physical/Reserved/Available badges and Recommended ROP.
   - Supervisor Reservations (`/supervisor/reservations`) with filters, Issue, Release (with reason), and Expire Due actions.
   - Employee tracking (`staff_my_requests.html`) showing `Approved — stock reserved`, expiry timestamps, and reservation-releasing cancellation.
   - Administrator Reports (`/admin/reports`) with stock utilization, department reservations, reorder recommendations, reconciliation status, and paginated ledger.

---

## 2. Production Deployment Prerequisites & Scheduled Expiration
- Live Supabase still holds the original 4-table schema; apply `001` → `002` → `003` → `004` → `005` in order after a `pg_dump` backup.
- Run `python manage_reservations.py legacy-report` after migration to review any pre-Phase-5 `Approved` requests lacking reservations.
- **Expiration Scheduling:** PostgreSQL does not auto-expire rows solely because `expires_at` exists. Schedule `python manage_reservations.py expire` via cron/Task Scheduler/Render Cron Job (e.g., hourly). Meanwhile, `sp_issue_uniform_request` blocks issuing any expired reservation even before the worker runs.
