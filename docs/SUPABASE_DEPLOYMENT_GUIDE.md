# UniTrack 2.0 — Supabase Production Deployment Guide (Phases 1–5)

This guide explains how to upgrade the live Supabase PostgreSQL database from the 4-table baseline schema to the complete Phase 5 schema using [SUPABASE_PHASE_1_TO_5_MIGRATION.sql](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/database/SUPABASE_PHASE_1_TO_5_MIGRATION.sql) and verify it with [SUPABASE_VERIFICATION.sql](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/database/SUPABASE_VERIFICATION.sql).

---

## 1. Pre-Deployment Checklist

1. Confirm a private backup of the live Supabase `public` schema and data has been captured before running any DDL.
2. Confirm no schema changes have been applied manually to live Supabase since preflight inspection (`users`, `uniforms`, `uniform_requests`, `uniform_history` only).
3. Schedule a brief maintenance window (estimated execution time: a few seconds; the migration runs in a single atomic transaction).

---

## 2. Executing the Consolidated Migration in Supabase SQL Editor

`database/SUPABASE_PHASE_1_TO_5_MIGRATION.sql` is a single atomic transaction (`BEGIN; ... COMMIT;`) containing:
- `schema_migrations` version tracking and a duplicate-application guard (aborts immediately if versions `001`–`005` or Phase 1–5 tables already exist).
- Exact tested SQL from migrations `001` through `005` in dependency order.
- Supabase Data API hardening (`REVOKE ALL` from `anon`/`authenticated`, `ENABLE ROW LEVEL SECURITY` on all 28 tables, and `security_invoker = true` on all 6 views).

### Steps

1. Open your Supabase project dashboard and navigate to **SQL Editor** -> **New query**.
2. Open [SUPABASE_PHASE_1_TO_5_MIGRATION.sql](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/database/SUPABASE_PHASE_1_TO_5_MIGRATION.sql) locally and copy its entire contents into the SQL Editor.
3. Click **Run**.
4. Confirm the query completes with **Success** and zero errors.
   - Because the entire script is wrapped in `BEGIN; ... COMMIT;`, any error automatically rolls back all statements so the database cannot be left in a partially migrated state.

> **Alternative (CLI):** If you run via `psql` using your local environment configuration, pass `-v ON_ERROR_STOP=1` so `psql` halts immediately on any error.

---

## 3. Post-Migration Verification

1. Open a new tab in **Supabase SQL Editor**.
2. Copy the contents of [SUPABASE_VERIFICATION.sql](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/database/SUPABASE_VERIFICATION.sql) (read-only `SELECT` queries) and click **Run**.
3. Verify the following expected results:
   - **Query 1 (`schema_migrations`):** `5` rows (`001`, `002`, `003`, `004`, `005`).
   - **Query 2 (Tables & RLS):** `28` rows, all with `exists_in_public = true` and `rls_enabled = true`.
   - **Query 3 (`anon`/`authenticated` Data API grants):** `0` rows returned.
   - **Query 4 (Views):** `6` rows, all with `exists_in_public = true`.
   - **Query 5 (Routines):** `19` functions/procedures (`fn_*`, `sp_*`, `trg_*`), all `security_definer = false`.
   - **Query 6 (Triggers):** `18` active triggers.
   - **Query 8 (Reconciliation):** `legacy_total_stock` (`20`) equals `inventory_on_hand_total` (`20`), `inventory_reserved_total` (`0`), `users_count` (`5`) equals `employees_count` (`5`).
   - **Query 10 (Balance check):** `0` rows returned.

---

## 4. Post-Migration Operational Steps

1. **Bootstrap an Administrator Account (if not already present):**
   - Run `python create_admin.py` against the production environment to create the first `Administrator` user.
2. **Legacy Approved Requests Reconciliation:**
   - The `2` pre-Phase-5 `Approved` requests (`#3` and `#4`) are preserved without automatic stock reservations. Review them with:
     ```bash
     python manage_reservations.py legacy-report
     python manage_reservations.py reconcile
     ```
   - Supervisors can either process/issue or cancel them through the controlled workflow.
3. **Reservation Expiration Worker:**
   - Reservation expiration is manually executable (`python manage_reservations.py expire --dry-run` / `python manage_reservations.py expire`) or can be wired to an external cron/Render Cron Job if automated expiration is desired.
