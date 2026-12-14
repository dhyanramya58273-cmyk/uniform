# UniTrack 2.0 — Stored Functions & Procedures

All routines are `SECURITY INVOKER` with `SET search_path = public, pg_temp` and no internal commits.

1. **`public.fn_get_variant_available_stock(p_variant_id INTEGER) RETURNS INTEGER`**
   - Returns `COALESCE(on_hand_quantity - reserved_quantity, 0)` from `inventory`.
2. **`public.fn_get_employee_entitlement_balance(p_entitlement_id INTEGER) RETURNS TABLE(allocated_quantity, issued_quantity, outstanding_quantity, remaining_quantity)`**
   - Authoritative balance calculation called by `models/entitlement_model.py:calculate_entitlement_balance()`.
3. **`public.fn_check_uniform_eligibility(p_user_id INTEGER, p_product_id INTEGER, p_category_id INTEGER, p_as_of DATE) RETURNS TABLE(eligible, reason, policy_id, employee_id)`**
   - Deterministic eligibility check in PostgreSQL.
4. **`public.fn_validate_request_transition(p_current_status, p_target_status, p_actor_role, p_is_owner, p_remarks) RETURNS BOOLEAN`**
   - Validates canonical request state machine rules.
5. **`public.sp_adjust_inventory(p_variant_id INTEGER, p_delta INTEGER, p_tx_type TEXT, p_reason TEXT, p_performed_by INTEGER)`**
   - Called by `models/catalog_model.py:adjust_variant_stock()`. Locks `inventory FOR UPDATE`, rejects `delta = 0` or negative resulting stock, sets `app.actor_user_id` & `app.change_reason`, updates `inventory`, and logs `inventory_transactions`.
6. **`public.sp_issue_uniform_request(p_request_id INTEGER, p_supervisor_user_id INTEGER)`**
   - Called by `services/request_service.py:issue_approved_request()`. Locks in fixed order (`uniform_requests` → `employee_entitlements` → `inventory`), checks `status = 'Approved'`, idempotency key `ISSUE-<id>`, and stock availability, then atomically updates `uniform_requests`, deducts `inventory`, inserts `inventory_transactions`, `entitlement_transactions`, and `uniform_history` (legacy).
