-- UniTrack 2.0 — Phase 3 Rollback Script
-- Reverts Phase 3 tables and request extensions while preserving Phase 1, Phase 2, and legacy records.

BEGIN;

DROP INDEX IF EXISTS uq_active_user_variant_request;
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_user_variant_request
    ON uniform_requests (user_id, variant_id)
    WHERE variant_id IS NOT NULL AND status IN ('Pending', 'Under Review', 'Approved', 'Issued');

DROP INDEX IF EXISTS uq_uniform_requests_idempotency;
ALTER TABLE uniform_requests DROP COLUMN IF EXISTS updated_at;
ALTER TABLE uniform_requests DROP COLUMN IF EXISTS rejection_reason;
ALTER TABLE uniform_requests DROP COLUMN IF EXISTS idempotency_key;
ALTER TABLE uniform_requests DROP COLUMN IF EXISTS policy_id;
ALTER TABLE uniform_requests DROP COLUMN IF EXISTS entitlement_id;

DROP TABLE IF EXISTS uniform_exception_requests;
DROP TABLE IF EXISTS request_status_history;
DROP TABLE IF EXISTS entitlement_transactions;
DROP TABLE IF EXISTS employee_entitlements;
DROP TABLE IF EXISTS department_uniform_eligibility;
DROP TABLE IF EXISTS uniform_policies;

COMMIT;
