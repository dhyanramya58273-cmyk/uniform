-- UniTrack 2.0 — Rollback 006: Unified Workspace & On-Behalf-Of Audit Attribution

BEGIN;

CREATE OR REPLACE FUNCTION public.fn_audit_trigger()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
DECLARE
    v_actor_id INTEGER := public.fn_actor_user_id();
    v_corr_id TEXT := NULLIF(current_setting('app.correlation_id', TRUE), '');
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
            entity_type, entity_id, old_values, new_values, source
        ) VALUES (
            v_actor_id, current_user, v_corr_id, 'INSERT',
            TG_TABLE_NAME, v_entity_id, NULL, v_new, v_source
        );
        RETURN NEW;
    ELSIF TG_OP = 'DELETE' THEN
        v_old := to_jsonb(OLD) - 'password';
        v_entity_id := COALESCE(v_old->>'id', NULL);
        INSERT INTO public.audit_logs (
            actor_user_id, actor_database_role, correlation_id, action,
            entity_type, entity_id, old_values, new_values, source
        ) VALUES (
            v_actor_id, current_user, v_corr_id, 'DELETE',
            TG_TABLE_NAME, v_entity_id, v_old, NULL, v_source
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
            entity_type, entity_id, old_values, new_values, source
        ) VALUES (
            v_actor_id, current_user, v_corr_id, 'UPDATE',
            TG_TABLE_NAME, v_entity_id, v_old_diff, v_new_diff, v_source
        );
        RETURN NEW;
    END IF;
    RETURN NULL;
END;
$$;

DROP FUNCTION IF EXISTS public.fn_on_behalf_of_user_id();
DROP INDEX IF EXISTS idx_audit_logs_on_behalf;
DROP INDEX IF EXISTS idx_audit_logs_workspace;

ALTER TABLE audit_logs
    DROP COLUMN IF EXISTS on_behalf_of_user_id,
    DROP COLUMN IF EXISTS effective_workspace;

COMMIT;
