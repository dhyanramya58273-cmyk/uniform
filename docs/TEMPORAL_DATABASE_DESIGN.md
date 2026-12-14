# UniTrack 2.0 — Temporal Database Design

## 1. `inventory_history` (Valid-Time Half-Open Intervals `[valid_from, valid_to)`)
- **Boundary Semantics:** `[valid_from, valid_to)` where `valid_to IS NULL` represents the current active version.
- **Constraints & Guarantees:**
  - `CHECK (valid_to IS NULL OR valid_to > valid_from)`
  - Partial unique index `uq_inventory_history_current ON inventory_history (inventory_id) WHERE valid_to IS NULL` guarantees at most one current version per inventory record.
  - Trigger `trg_inventory_history_no_overlap` checks `tstzrange(valid_from, COALESCE(valid_to, 'infinity'), '[)') && ...` to reject overlapping intervals.
  - Multiple updates within the same transaction advance `v_now := GREATEST(clock_timestamp(), v_prev_from + interval '1 microsecond')` so sequential versions remain strictly non-overlapping.
- **As-Of Query Pattern:**
  ```sql
  SELECT * FROM inventory_history
  WHERE inventory_id = :id
    AND valid_from <= :ts
    AND (valid_to IS NULL OR valid_to > :ts);
  ```
- **Baseline Coverage:** Seeded at Phase 4 installation time (`clock_timestamp()`); no historical dates prior to installation are fabricated.

## 2. `uniform_policy_history`
- Preserves prior `uniform_policies` versions (`version_number` 1, 2, ...) whenever policy rules, quantities, renewal intervals, dates, or active flags change.
