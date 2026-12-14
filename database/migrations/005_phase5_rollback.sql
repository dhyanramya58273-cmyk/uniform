-- UniTrack 2.0 — Phase 5 Rollback Script
-- Reverts Phase 5 stock_reservations, Phase 5 procedures/views, and inventory_transactions extensions.

BEGIN;

DROP VIEW IF EXISTS public.v_reserved_stock_by_department;
DROP VIEW IF EXISTS public.v_active_reservations;

DROP PROCEDURE IF EXISTS public.sp_expire_stock_reservation(INTEGER, INTEGER);
DROP PROCEDURE IF EXISTS public.sp_release_stock_reservation(INTEGER, INTEGER, TEXT, TEXT);
DROP PROCEDURE IF EXISTS public.sp_approve_and_reserve_request(INTEGER, INTEGER, INTEGER);

DROP TRIGGER IF EXISTS trg_inventory_transactions_immutable ON inventory_transactions;
DROP FUNCTION IF EXISTS public.fn_prevent_inventory_tx_mutation();

DROP INDEX IF EXISTS uq_inventory_transactions_idempotency;
ALTER TABLE inventory_transactions DROP COLUMN IF EXISTS idempotency_key;
ALTER TABLE inventory_transactions DROP COLUMN IF EXISTS reserved_after;
ALTER TABLE inventory_transactions DROP COLUMN IF EXISTS reserved_before;
ALTER TABLE inventory_transactions DROP COLUMN IF EXISTS reserved_delta;
ALTER TABLE inventory_transactions DROP COLUMN IF EXISTS reservation_id;

DROP TABLE IF EXISTS public.stock_reservations;

ALTER TABLE inventory DROP CONSTRAINT IF EXISTS chk_inv_target_nonneg;
ALTER TABLE inventory DROP CONSTRAINT IF EXISTS chk_inv_lookback_pos;
ALTER TABLE inventory DROP CONSTRAINT IF EXISTS chk_inv_safety_nonneg;
ALTER TABLE inventory DROP CONSTRAINT IF EXISTS chk_inv_lead_time_nonneg;
ALTER TABLE inventory DROP COLUMN IF EXISTS target_stock_level;
ALTER TABLE inventory DROP COLUMN IF EXISTS lookback_days;
ALTER TABLE inventory DROP COLUMN IF EXISTS safety_stock;
ALTER TABLE inventory DROP COLUMN IF EXISTS lead_time_days;

COMMIT;
