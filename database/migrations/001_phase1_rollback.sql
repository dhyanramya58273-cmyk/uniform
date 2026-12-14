-- UniTrack 2.0 — Phase 1 Rollback Script
-- Reverts Phase 1 schema additions while preserving legacy users, uniforms, uniform_requests, and uniform_history.

BEGIN;

DROP INDEX IF EXISTS uq_active_user_variant_request;
DROP INDEX IF EXISTS idx_inventory_transactions_variant;
DROP INDEX IF EXISTS idx_uniform_requests_status;
DROP INDEX IF EXISTS idx_uniform_requests_variant;
DROP INDEX IF EXISTS idx_uniform_requests_user;
DROP INDEX IF EXISTS idx_uniform_variants_product;
DROP INDEX IF EXISTS idx_uniform_products_category;
DROP INDEX IF EXISTS idx_size_options_category;

ALTER TABLE uniform_requests DROP CONSTRAINT IF EXISTS chk_uniform_requests_qty_positive;
ALTER TABLE uniform_requests DROP COLUMN IF EXISTS requested_sku;
ALTER TABLE uniform_requests DROP COLUMN IF EXISTS requested_size_label;
ALTER TABLE uniform_requests DROP COLUMN IF EXISTS requested_product_name;
ALTER TABLE uniform_requests DROP COLUMN IF EXISTS quantity_requested;
ALTER TABLE uniform_requests DROP COLUMN IF EXISTS variant_id;

DROP TABLE IF EXISTS inventory_transactions;
DROP TABLE IF EXISTS inventory;
DROP TABLE IF EXISTS uniform_variants;
DROP TABLE IF EXISTS uniform_products;
DROP TABLE IF EXISTS size_options;
DROP TABLE IF EXISTS categories;

COMMIT;
