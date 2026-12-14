-- UniTrack 2.0 — Phase 2 Rollback Script
-- Reverts Phase 2 tables while preserving Phase 1 catalog/inventory and legacy users/uniforms/requests.

BEGIN;

DROP TABLE IF EXISTS employee_status_history;
DROP TABLE IF EXISTS employee_size_profiles;

ALTER TABLE size_options DROP CONSTRAINT IF EXISTS uq_size_options_id_category;

DROP TABLE IF EXISTS employees;
DROP TABLE IF EXISTS designations;
DROP TABLE IF EXISTS departments;

ALTER TABLE users DROP COLUMN IF EXISTS is_active;

COMMIT;
