-- UniTrack 2.0 — Phase 4 Rollback Script
-- Reverts Phase 4 views, stored functions/procedures, triggers, and Phase 4 tables while preserving Phase 1-3 data.

BEGIN;

DROP VIEW IF EXISTS public.v_uniform_distribution_summary;
DROP VIEW IF EXISTS public.v_request_status_summary;
DROP VIEW IF EXISTS public.v_employee_entitlement_summary;
DROP VIEW IF EXISTS public.v_department_uniform_demand;
DROP VIEW IF EXISTS public.v_low_stock_variants;
DROP VIEW IF EXISTS public.v_inventory_availability;

DROP PROCEDURE IF EXISTS public.sp_issue_uniform_request(INTEGER, INTEGER);
DROP PROCEDURE IF EXISTS public.sp_adjust_inventory(INTEGER, INTEGER, TEXT, TEXT, INTEGER);
DROP FUNCTION IF EXISTS public.fn_validate_request_transition(TEXT, TEXT, TEXT, BOOLEAN, TEXT);
DROP FUNCTION IF EXISTS public.fn_check_uniform_eligibility(INTEGER, INTEGER, INTEGER, DATE);
DROP FUNCTION IF EXISTS public.fn_get_employee_entitlement_balance(INTEGER);
DROP FUNCTION IF EXISTS public.fn_get_variant_available_stock(INTEGER);

DROP TRIGGER IF EXISTS trg_eca_policy_version ON uniform_policies;
DROP FUNCTION IF EXISTS public.fn_eca_policy_version_history() CASCADE;

DROP TRIGGER IF EXISTS trg_eca_employee_status ON employees;
DROP FUNCTION IF EXISTS public.fn_eca_employee_status_history() CASCADE;

DROP TRIGGER IF EXISTS trg_eca_exception_notify ON uniform_exception_requests;
DROP FUNCTION IF EXISTS public.fn_eca_exception_notify() CASCADE;

DROP TRIGGER IF EXISTS trg_eca_request_status ON uniform_requests;
DROP FUNCTION IF EXISTS public.fn_eca_request_status_history_and_notify() CASCADE;

DROP TRIGGER IF EXISTS trg_eca_inventory_alert_and_history ON inventory;
DROP FUNCTION IF EXISTS public.fn_eca_inventory_alert_and_history() CASCADE;

DO $$
DECLARE
    t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'inventory', 'uniform_products', 'uniform_variants',
        'uniform_requests', 'employees', 'departments',
        'uniform_policies', 'department_uniform_eligibility', 'users'
    ]
    LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS trg_audit_%I ON %I;', t, t);
    END LOOP;
END $$;

DROP FUNCTION IF EXISTS public.fn_audit_trigger() CASCADE;
DROP FUNCTION IF EXISTS public.fn_actor_user_id() CASCADE;

DROP TRIGGER IF EXISTS trg_inventory_history_no_overlap ON public.inventory_history;
DROP FUNCTION IF EXISTS public.fn_prevent_inventory_history_overlap();

DROP TRIGGER IF EXISTS trg_audit_logs_immutable ON public.audit_logs;
DROP FUNCTION IF EXISTS public.fn_prevent_audit_log_mutation();

DROP TABLE IF EXISTS public.uniform_policy_history;
DROP TABLE IF EXISTS public.inventory_history;
DROP TABLE IF EXISTS public.notifications;
DROP TABLE IF EXISTS public.inventory_alerts;
DROP TABLE IF EXISTS public.audit_logs;

COMMIT;
