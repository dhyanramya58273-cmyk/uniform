-- =============================================================================
-- UniTrack 2.0 — Read-Only Post-Migration Verification Script (Phases 1 to 5)
-- =============================================================================
-- Safe to run in Supabase SQL Editor or psql. Contains ONLY SELECT queries.
-- =============================================================================

-- 1. Migration Versions Recorded
SELECT version, description, applied_at
FROM public.schema_migrations
ORDER BY version;

-- 2. Expected Tables & Row Level Security Status
WITH expected_tables(table_name) AS (
    VALUES
        ('users'), ('uniforms'), ('uniform_requests'), ('uniform_history'),
        ('categories'), ('size_options'), ('uniform_products'), ('uniform_variants'),
        ('inventory'), ('inventory_transactions'),
        ('departments'), ('designations'), ('employees'),
        ('employee_size_profiles'), ('employee_status_history'),
        ('uniform_policies'), ('department_uniform_eligibility'),
        ('employee_entitlements'), ('entitlement_transactions'),
        ('request_status_history'), ('uniform_exception_requests'),
        ('audit_logs'), ('inventory_alerts'), ('notifications'),
        ('inventory_history'), ('uniform_policy_history'),
        ('stock_reservations'), ('schema_migrations')
)
SELECT
    e.table_name,
    (t.tablename IS NOT NULL) AS exists_in_public,
    COALESCE(c.relrowsecurity, FALSE) AS rls_enabled
FROM expected_tables e
LEFT JOIN pg_tables t
    ON t.schemaname = 'public' AND t.tablename = e.table_name
LEFT JOIN pg_class c
    ON c.relname = e.table_name
    AND c.relnamespace = (SELECT oid FROM pg_namespace WHERE nspname = 'public')
ORDER BY e.table_name;

-- 3. Supabase Data API Exposure Check (should return 0 rows)
SELECT table_name, grantee, privilege_type
FROM information_schema.role_table_grants
WHERE table_schema = 'public'
  AND grantee IN ('anon', 'authenticated')
  AND privilege_type IN ('SELECT', 'INSERT', 'UPDATE', 'DELETE')
ORDER BY table_name, grantee, privilege_type;

-- 4. Expected Views (Phases 4 & 5)
WITH expected_views(view_name) AS (
    VALUES
        ('v_inventory_availability'),
        ('v_low_stock_variants'),
        ('v_department_uniform_demand'),
        ('v_employee_entitlement_summary'),
        ('v_request_status_summary'),
        ('v_uniform_distribution_summary'),
        ('v_active_reservations'),
        ('v_reserved_stock_by_department')
)
SELECT
    e.view_name,
    (v.table_name IS NOT NULL) AS exists_in_public
FROM expected_views e
LEFT JOIN information_schema.views v
    ON v.table_schema = 'public' AND v.table_name = e.view_name
ORDER BY e.view_name;

-- 5. Stored Functions and Procedures
SELECT
    p.proname AS routine_name,
    CASE p.prokind
        WHEN 'f' THEN 'FUNCTION'
        WHEN 'p' THEN 'PROCEDURE'
        ELSE p.prokind::TEXT
    END AS routine_type,
    p.prosecdef AS security_definer
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'public'
  AND (p.proname LIKE 'fn_%' OR p.proname LIKE 'sp_%' OR p.proname LIKE 'trg_%')
ORDER BY routine_type, routine_name;

-- 6. Active Triggers on Public Tables
SELECT
    event_object_table AS table_name,
    trigger_name,
    action_timing,
    string_agg(event_manipulation, ', ' ORDER BY event_manipulation) AS events
FROM information_schema.triggers
WHERE trigger_schema = 'public'
GROUP BY event_object_table, trigger_name, action_timing
ORDER BY event_object_table, trigger_name;

-- 7. Critical Inventory & Reservation Constraints
SELECT
    tc.table_name,
    tc.constraint_name,
    tc.constraint_type,
    pg_get_constraintdef(c.oid) AS definition
FROM information_schema.table_constraints tc
JOIN pg_constraint c ON c.conname = tc.constraint_name
JOIN pg_namespace n ON n.oid = c.connamespace AND n.nspname = tc.table_schema
WHERE tc.table_schema = 'public'
  AND tc.table_name IN ('inventory', 'stock_reservations', 'employee_entitlements', 'audit_logs', 'notifications')
  AND tc.constraint_type IN ('CHECK', 'UNIQUE', 'FOREIGN KEY')
ORDER BY tc.table_name, tc.constraint_type, tc.constraint_name;

-- 8. Stock & Data Migration Reconciliation
SELECT
    (SELECT COUNT(*) FROM public.users) AS users_count,
    (SELECT COUNT(*) FROM public.employees) AS employees_count,
    (SELECT COUNT(*) FROM public.uniforms) AS legacy_uniforms_count,
    (SELECT COALESCE(SUM(quantity), 0) FROM public.uniforms) AS legacy_total_stock,
    (SELECT COUNT(*) FROM public.uniform_variants) AS variants_count,
    (SELECT COALESCE(SUM(on_hand_quantity), 0) FROM public.inventory) AS inventory_on_hand_total,
    (SELECT COALESCE(SUM(reserved_quantity), 0) FROM public.inventory) AS inventory_reserved_total,
    (SELECT COALESCE(SUM(on_hand_quantity - reserved_quantity), 0) FROM public.inventory) AS inventory_available_total,
    (SELECT COUNT(*) FROM public.uniform_requests) AS requests_count,
    (SELECT COUNT(*) FROM public.uniform_history) AS legacy_history_count;

-- 9. Legacy Approved Requests vs. Active Stock Reservations
SELECT
    ur.status,
    COUNT(*) AS request_count,
    COUNT(sr.id) AS active_reservation_count
FROM public.uniform_requests ur
LEFT JOIN public.stock_reservations sr
    ON sr.request_id = ur.id AND sr.reservation_status = 'Active'
GROUP BY ur.status
ORDER BY ur.status;

-- 10. Inventory vs. Active Reservation Balance Check (should return 0 rows)
SELECT
    i.id AS inventory_id,
    i.variant_id,
    i.on_hand_quantity,
    i.reserved_quantity,
    COALESCE(SUM(sr.reserved_quantity), 0) AS active_reservations_sum
FROM public.inventory i
LEFT JOIN public.stock_reservations sr
    ON sr.inventory_id = i.id AND sr.reservation_status = 'Active'
GROUP BY i.id, i.variant_id, i.on_hand_quantity, i.reserved_quantity
HAVING i.reserved_quantity <> COALESCE(SUM(sr.reserved_quantity), 0)
    OR i.on_hand_quantity < 0
    OR i.reserved_quantity < 0
    OR i.reserved_quantity > i.on_hand_quantity;
