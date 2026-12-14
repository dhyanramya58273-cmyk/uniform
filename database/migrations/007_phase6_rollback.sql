-- UniTrack 2.0 — Phase 6 Rollback: Secure QR-Based Uniform Distribution

BEGIN;

DROP VIEW IF EXISTS public.v_daily_distribution_counts;
DROP VIEW IF EXISTS public.v_distribution_analytics_summary;

DROP TRIGGER IF EXISTS trg_eca_invalidate_pass_user ON users;
DROP TRIGGER IF EXISTS trg_eca_invalidate_pass_employee ON employees;
DROP TRIGGER IF EXISTS trg_eca_invalidate_pass_request ON uniform_requests;
DROP TRIGGER IF EXISTS trg_eca_invalidate_pass_reservation ON stock_reservations;

DROP FUNCTION IF EXISTS public.fn_eca_invalidate_pass_on_user_active();
DROP FUNCTION IF EXISTS public.fn_eca_invalidate_pass_on_employee_status();
DROP FUNCTION IF EXISTS public.fn_eca_invalidate_pass_on_request();
DROP FUNCTION IF EXISTS public.fn_eca_invalidate_pass_on_reservation();

DROP TRIGGER IF EXISTS trg_audit_distribution_receipts ON distribution_receipts;
DROP TRIGGER IF EXISTS trg_audit_collection_passes ON collection_passes;
DROP TRIGGER IF EXISTS trg_distribution_receipts_immutable ON distribution_receipts;
DROP FUNCTION IF EXISTS public.fn_prevent_receipt_mutation();

DROP TABLE IF EXISTS public.distribution_receipts;
DROP TABLE IF EXISTS public.collection_passes;

DROP PROCEDURE IF EXISTS public.sp_issue_uniform_request(INTEGER, INTEGER, INTEGER, VARCHAR);

CREATE OR REPLACE PROCEDURE public.sp_issue_uniform_request(
    p_request_id INTEGER,
    p_supervisor_user_id INTEGER
)
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
DECLARE
    v_req RECORD;
    v_inv RECORD;
    v_res RECORD;
    v_today DATE := CURRENT_DATE;
BEGIN
    SELECT id, user_id, uniform_id, variant_id, COALESCE(quantity_requested, 1) AS qty_req,
           status, entitlement_id
    INTO v_req
    FROM public.uniform_requests
    WHERE id = p_request_id
    FOR UPDATE;

    IF NOT FOUND THEN RAISE EXCEPTION 'Uniform request not found.'; END IF;
    IF v_req.status = 'Completed' THEN RAISE EXCEPTION 'Completed requests cannot be modified.'; END IF;
    IF v_req.status <> 'Approved' THEN RAISE EXCEPTION 'Uniform request cannot be issued in its current status.'; END IF;
    IF v_req.variant_id IS NULL THEN RAISE EXCEPTION 'Request is missing a linked uniform variant.'; END IF;

    IF v_req.entitlement_id IS NOT NULL THEN
        PERFORM id FROM public.employee_entitlements WHERE id = v_req.entitlement_id FOR UPDATE;
        IF EXISTS (SELECT 1 FROM public.entitlement_transactions WHERE idempotency_key = 'ISSUE-' || p_request_id::TEXT) THEN
            RAISE EXCEPTION 'Allowance already consumed for this request.';
        END IF;
    END IF;

    SELECT id, on_hand_quantity, reserved_quantity INTO v_inv
    FROM public.inventory WHERE variant_id = v_req.variant_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Inventory record not found for requested variant.'; END IF;

    SELECT id, variant_id, reserved_quantity, reservation_status, expires_at INTO v_res
    FROM public.stock_reservations WHERE request_id = p_request_id AND reservation_status = 'Active' FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Cannot issue: no active stock reservation exists for this request.'; END IF;
    IF v_res.expires_at IS NOT NULL AND v_res.expires_at <= CURRENT_TIMESTAMP THEN RAISE EXCEPTION 'Cannot issue: stock reservation has expired.'; END IF;
    IF v_res.variant_id <> v_req.variant_id OR v_res.reserved_quantity <> v_req.qty_req THEN RAISE EXCEPTION 'Reservation mismatch with request variant or quantity.'; END IF;
    IF v_inv.on_hand_quantity < v_req.qty_req OR v_inv.reserved_quantity < v_req.qty_req THEN RAISE EXCEPTION 'Insufficient physical or reserved stock for issuance.'; END IF;

    IF p_supervisor_user_id IS NOT NULL THEN
        PERFORM set_config('app.actor_user_id', p_supervisor_user_id::TEXT, TRUE);
    END IF;
    PERFORM set_config('app.change_reason', 'Issued ' || v_req.qty_req || ' unit(s) for REQ-' || LPAD(p_request_id::TEXT, 3, '0'), TRUE);

    UPDATE public.stock_reservations SET reservation_status = 'Consumed', consumed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = v_res.id;
    UPDATE public.uniform_requests SET status = 'Issued', issued_date = v_today, updated_at = CURRENT_TIMESTAMP WHERE id = p_request_id AND status = 'Approved';
    UPDATE public.inventory SET on_hand_quantity = on_hand_quantity - v_req.qty_req, reserved_quantity = reserved_quantity - v_req.qty_req, updated_at = CURRENT_TIMESTAMP WHERE id = v_inv.id;

    INSERT INTO public.inventory_transactions (
        variant_id, request_id, reservation_id, delta, quantity_before, quantity_after,
        reserved_delta, reserved_before, reserved_after, transaction_type, reason, performed_by, idempotency_key
    ) VALUES (
        v_req.variant_id, p_request_id, v_res.id, -v_req.qty_req, v_inv.on_hand_quantity, v_inv.on_hand_quantity - v_req.qty_req,
        -v_req.qty_req, v_inv.reserved_quantity, v_inv.reserved_quantity - v_req.qty_req,
        'ISSUE', 'Issued for REQ-' || LPAD(p_request_id::TEXT, 3, '0'), p_supervisor_user_id, 'ISSUE-' || p_request_id::TEXT
    );

    IF v_req.entitlement_id IS NOT NULL THEN
        INSERT INTO public.entitlement_transactions (
            entitlement_id, request_id, quantity, transaction_type, performed_by, idempotency_key
        ) VALUES (
            v_req.entitlement_id, p_request_id, v_req.qty_req, 'ISSUE', p_supervisor_user_id, 'ISSUE-' || p_request_id::TEXT
        );
    END IF;

    INSERT INTO public.uniform_history (user_id, uniform_id, processed_date, issued_date, status)
    VALUES (v_req.user_id, v_req.uniform_id, v_today, v_today, 'Issued');
END;
$$;

COMMIT;
