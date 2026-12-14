# UniTrack 2.0 — Phase 1 Migration & Rollback Guide

---

## 1. Migration Preview (Local PostgreSQL Reference)

Executed read-only via `python database/migration_preview.py --local`:

- **Existing `users`:** `4`
- **Existing `uniforms`:** `5`
- **Existing `uniform_requests`:** `2`
- **Existing `uniform_history`:** `0`
- **Proposed `uniform_products`:** `5` (1:1 mapping via `legacy_uniform_id`, no unsafe name merging)
- **Proposed `uniform_variants`:** `5`
- **Stock Reconciliation:** Legacy sum = `109` → Migrated `inventory.on_hand_quantity` sum = `109`
- **Invalid/Negative Records:** `0`

### Legacy Mapping Preview
| Legacy ID | Uniform Name | Category | Size | Stock | Proposed Product / SKU |
| :--- | :--- | :--- | :--- | :---: | :--- |
| `UNI-004` | Formal Shirt | Shirt | `M` | `24` | `PRD-0004` / `SKU-0004-M` |
| `UNI-005` | Formal Trousers | Trousers | `L` | `30` | `PRD-0005` / `SKU-0005-L` |
| `UNI-006` | Safety Jacket | Jacket | `XL` | `15` | `PRD-0006` / `SKU-0006-XL` |
| `UNI-007` | Security Shirt | Shirt | `L` | `30` | `PRD-0007` / `SKU-0007-L` |
| `UNI-008` | Safety Vest | Safety Gear | `M` | `10` | `PRD-0008` / `SKU-0008-M` |

---

## 2. Applying the Migration (After Approval)

1. Take a PostgreSQL backup before applying to any live database:
   ```powershell
   pg_dump "<DATABASE_URL>" -Fc -f pre_phase1_backup.dump
   ```
2. Run the read-only preview:
   ```powershell
   python database/migration_preview.py
   ```
3. Apply `database/migrations/001_phase1_catalog_variants_inventory.sql` inside its transaction:
   ```powershell
   psql "<DATABASE_URL>" -v ON_ERROR_STOP=1 -f database/migrations/001_phase1_catalog_variants_inventory.sql
   ```
4. Verify stock reconciliation (`SUM(uniforms.quantity) == SUM(inventory.on_hand_quantity)` for legacy rows) and test `GET /test-db`.

---

## 3. Rollback & Recovery Procedure

Because `001_phase1_catalog_variants_inventory.sql` is non-destructive (legacy `uniforms`, `uniform_requests.uniform_id`, `users`, and `uniform_history` remain untouched):

1. Revert the schema additions cleanly using:
   ```powershell
   psql "<DATABASE_URL>" -v ON_ERROR_STOP=1 -f database/migrations/001_phase1_rollback.sql
   ```
2. If you need to restore a point-in-time snapshot including any post-migration data, restore from `pre_phase1_backup.dump`:
   ```powershell
   pg_restore --clean --if-exists -d "<DATABASE_URL>" pre_phase1_backup.dump
   ```
3. Rollback script `001_phase1_rollback.sql` was verified in an isolated PostgreSQL schema (`rollback_test`) during Phase 1 acceptance testing, leaving only the 4 original tables (`uniform_history`, `uniform_requests`, `uniforms`, `users`).
