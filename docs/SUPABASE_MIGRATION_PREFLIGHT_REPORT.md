# UniTrack 2.0 — Supabase Migration Preflight Report (Phases 1–5)

**Status:** Ready for production execution (not yet applied to live Supabase)  
**Target Environment:** Live Supabase PostgreSQL (`public` schema)  
**Migration Artifact:** [SUPABASE_PHASE_1_TO_5_MIGRATION.sql](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/database/SUPABASE_PHASE_1_TO_5_MIGRATION.sql)  
**Verification Script:** [SUPABASE_VERIFICATION.sql](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/database/SUPABASE_VERIFICATION.sql)

---

## 1. Live Supabase Schema Inspection (Read-Only)

Read-only inspection of the live Supabase `public` schema confirmed it currently runs the original 4-table baseline schema:

| Table | Live Row Count | Primary Key | Constraints & Indexes |
| --- | ---: | --- | --- |
| `users` | 5 | `id` (integer) | `UNIQUE (email)`, `UNIQUE (employee_id)` |
| `uniforms` | 2 | `id` (integer) | `CHECK (quantity >= 0)`, `UNIQUE (uniform_name, size, category)` |
| `uniform_requests` | 4 | `id` (integer) | FK `user_id -> users(id)`, FK `uniform_id -> uniforms(id)` |
| `uniform_history` | 0 | `id` (integer) | FK `user_id -> users(id)`, FK `uniform_id -> uniforms(id)` |

### Live Data Snapshot Summary

- **Users by role:** `Staff Member` (3), `Store Supervisor` (2)
- **Inventory (`uniforms`):**
  - ID `1`: `MITM` | Category: `Shirt` | Size: `L` | Quantity: `10` | Status: `Active`
  - ID `2`: `formal` | Category: `Shirt` | Size: `S` | Quantity: `10` | Status: `Active`
  - **Total physical stock:** `20` units across `2` records
- **Requests (`uniform_requests`):**
  - `Approved`: `2` (legacy pre-Phase-5 approved requests)
  - `Completed`: `1`
  - `Issued`: `1`
- **Functions, Triggers, Views:** `0` custom functions/procedures, `0` triggers, `0` views in `public`

### Comparison with Tested Baseline (`database/schema.sql`)

- Live Supabase table names, column names, data types, nullability, defaults, foreign keys, and unique/check constraints match [schema.sql](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/database/schema.sql) with **zero schema drift**.

---

## 2. Live Supabase Security & API Exposure Findings

- **Row Level Security (RLS):** Currently `disabled` (`relrowsecurity = false`) on all 4 baseline tables.
- **Data API (`anon`, `authenticated`) Grants:** Currently `REFERENCES, TRIGGER, TRUNCATE` only (no `SELECT`, `INSERT`, `UPDATE`, or `DELETE` privileges).
- **Hardening Included in Consolidated Migration:**
  - `REVOKE ALL` on all `public` tables, sequences, and routines from `anon` and `authenticated` (guarded by `pg_roles` existence checks).
  - `ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ... FROM anon, authenticated`.
  - `ALTER TABLE ... ENABLE ROW LEVEL SECURITY` on all 28 tables (without permissive `anon`/`authenticated` policies, blocking direct PostgREST exposure of employee profiles, audit logs, notifications, entitlements, and reservations while preserving backend Flask access via the privileged PostgreSQL connection).
  - `ALTER VIEW ... SET (security_invoker = true)` on all 6 reporting views.

---

## 3. Private Backup Verification

- A full schema + data SQL backup of the live Supabase `public` tables (`users`, `uniforms`, `uniform_requests`, `uniform_history`) was generated and stored privately outside the Git repository (`4,152` bytes).
- The backup was successfully restored into a disposable local PostgreSQL database (`uniform_distribution_supabase_dryrun`) prior to testing the consolidated migration.

---

## 4. Disposable Database Dry-Run & Reconciliation Results

Executed [SUPABASE_PHASE_1_TO_5_MIGRATION.sql](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/database/SUPABASE_PHASE_1_TO_5_MIGRATION.sql) and [SUPABASE_VERIFICATION.sql](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/database/SUPABASE_VERIFICATION.sql) against the restored disposable database:

- **Single-Transaction Execution:** `SUCCESS` (`0` errors; wrapped in `BEGIN; ... COMMIT;`).
- **Duplicate-Application Guard:** Verified `schema_migrations` check aborts re-execution with an explicit exception (`Migration aborted: versions already recorded in schema_migrations (001, 002, 003, 004, 005).`).
- **Object Verification:**
  - `28 / 28` expected tables present, all with `rls_enabled = true`.
  - `0` `SELECT`/`INSERT`/`UPDATE`/`DELETE` grants for `anon` or `authenticated`.
  - `6 / 6` views present (`v_inventory_availability`, `v_low_stock_variants`, `v_department_uniform_demand`, `v_employee_entitlement_summary`, `v_request_status_summary`, `v_uniform_distribution_summary`).
  - `19` routines (`fn_*` / `sp_*`, all `SECURITY INVOKER`).
  - `18` active triggers across audit, ECA, immutability, and temporal overlap guards.
- **Data & Stock Reconciliation:**
  - `users`: `5` -> `employees`: `5` (all preserved)
  - `uniforms`: `2` (total `20`) -> `uniform_variants`: `2`, `inventory.on_hand_quantity`: `20`, `inventory.reserved_quantity`: `0`, `available_quantity`: `20`
  - `uniform_requests`: `4` preserved (`Approved`: `2`, `Completed`: `1`, `Issued`: `1`)
  - `run_reconciliation_checks()`: `healthy = true`, `discrepancy_count = 0`
  - `get_legacy_approved_requests_report()`:
    - Request `#3` (`formal`, variant `#1`, qty `1`): available stock `10`, `sufficient_to_reserve = true`, `0` auto-reservations created.
    - Request `#4` (`MITM`, variant `#2`, qty `1`): available stock `10`, `sufficient_to_reserve = true`, `0` auto-reservations created.
