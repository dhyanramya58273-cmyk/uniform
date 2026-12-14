-- UniTrack 2.0 — Migration 006: Unified Workspace & On-Behalf-Of Audit Attribution
-- Non-destructive, transactional PostgreSQL migration.

BEGIN;

ALTER TABLE audit_logs
    ADD COLUMN IF NOT EXISTS effective_workspace VARCHAR(40),
    ADD COLUMN IF NOT EXISTS on_behalf_of_user_id INTEGER REFERENCES users(id);

CREATE INDEX IF NOT EXISTS idx_audit_logs_workspace
    ON audit_logs (effective_workspace, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_logs_on_behalf
    ON audit_logs (on_behalf_of_user_id, created_at DESC);

CREATE OR REPLACE FUNCTION public.fn_on_behalf_of_user_id()
RETURNS INTEGER
LANGUAGE plpgsql
STABLE
SET search_path = public, pg_temp
AS $$
DECLARE
    v_val TEXT;
BEGIN
    v_val := NULLIF(current_setting('app.on_behalf_of_user_id', TRUE), '');
    IF v_val IS NULL THEN
        RETURN NULL;
    END IF;
    RETURN v_val::INTEGER;
EXCEPTION WHEN OTHERS THEN
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION public.fn_audit_trigger()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
DECLARE
    v_actor_id INTEGER := public.fn_actor_user_id();
    v_corr_id TEXT := NULLIF(current_setting('app.correlation_id', TRUE), '');
    v_workspace TEXT := NULLIF(current_setting('app.effective_workspace', TRUE), '');
    v_on_behalf_id INTEGER := public.fn_on_behalf_of_user_id();
    v_source TEXT := CASE WHEN v_actor_id IS NOT NULL THEN 'APPLICATION' ELSE 'DATABASE' END;
    v_old JSONB;
    v_new JSONB;
    v_old_diff JSONB := '{}'::jsonb;
    v_new_diff JSONB := '{}'::jsonb;
    v_key TEXT;
    v_entity_id TEXT;
BEGIN
    IF TG_OP = 'INSERT' THEN
        v_new := to_jsonb(NEW) - 'password';
        v_entity_id := COALESCE(v_new->>'id', NULL);
        INSERT INTO public.audit_logs (
            actor_user_id, actor_database_role, correlation_id, action,
            entity_type, entity_id, old_values, new_values, source,
            effective_workspace, on_behalf_of_user_id
        ) VALUES (
            v_actor_id, current_user, v_corr_id, 'INSERT',
            TG_TABLE_NAME, v_entity_id, NULL, v_new, v_source,
            v_workspace, v_on_behalf_id
        );
        RETURN NEW;
    ELSIF TG_OP = 'DELETE' THEN
        v_old := to_jsonb(OLD) - 'password';
        v_entity_id := COALESCE(v_old->>'id', NULL);
        INSERT INTO public.audit_logs (
            actor_user_id, actor_database_role, correlation_id, action,
            entity_type, entity_id, old_values, new_values, source,
            effective_workspace, on_behalf_of_user_id
        ) VALUES (
            v_actor_id, current_user, v_corr_id, 'DELETE',
            TG_TABLE_NAME, v_entity_id, v_old, NULL, v_source,
            v_workspace, v_on_behalf_id
        );
        RETURN OLD;
    ELSIF TG_OP = 'UPDATE' THEN
        v_old := to_jsonb(OLD) - 'password';
        v_new := to_jsonb(NEW) - 'password';
        FOR v_key IN SELECT key FROM jsonb_object_keys(v_new) AS key LOOP
            IF v_key IN ('updated_at') THEN
                CONTINUE;
            END IF;
            IF (v_old->v_key) IS DISTINCT FROM (v_new->v_key) THEN
                v_old_diff := v_old_diff || jsonb_build_object(v_key, v_old->v_key);
                v_new_diff := v_new_diff || jsonb_build_object(v_key, v_new->v_key);
            END IF;
        END LOOP;

        IF v_new_diff = '{}'::jsonb THEN
            RETURN NEW;
        END IF;

        v_entity_id := COALESCE(v_new->>'id', NULL);
        INSERT INTO public.audit_logs (
            actor_user_id, actor_database_role, correlation_id, action,
            entity_type, entity_id, old_values, new_values, source,
            effective_workspace, on_behalf_of_user_id
        ) VALUES (
            v_actor_id, current_user, v_corr_id, 'UPDATE',
            TG_TABLE_NAME, v_entity_id, v_old_diff, v_new_diff, v_source,
            v_workspace, v_on_behalf_id
        );
        RETURN NEW;
    END IF;
    RETURN NULL;
END;
$$;

ALTER VIEW IF EXISTS public.v_active_reservations SET (security_invoker = true);
ALTER VIEW IF EXISTS public.v_reserved_stock_by_department SET (security_invoker = true);

CREATE TABLE IF NOT EXISTS public.schema_migrations (
    version VARCHAR(32) PRIMARY KEY,
    description TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

INSERT INTO public.schema_migrations (version, description)
VALUES ('006', 'Unified Workspace & On-Behalf-Of Audit Attribution + Phase 5 View Security')
ON CONFLICT (version) DO NOTHING;

COMMIT;
