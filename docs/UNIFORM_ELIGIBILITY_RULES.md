# UniTrack 2.0 — Uniform Eligibility & Entitlement Rules

---

## 1. Policy Precedence Rules (`models/eligibility_model.py`)
When evaluating whether an active employee in department `D` (with optional designation `G`) is eligible for product `P` (in category `C`) on date `as_of`:
1. **Specificity Rank 1:** Designation-specific + Product-specific (`designation_id = G AND product_id = P`)
2. **Specificity Rank 2:** Designation-specific + Category-wide (`designation_id = G AND product_id IS NULL`)
3. **Specificity Rank 3:** Department-wide + Product-specific (`designation_id IS NULL AND product_id = P`)
4. **Specificity Rank 4:** Department-wide + Category-wide (`designation_id IS NULL AND product_id IS NULL`)

Among matching active policies (`is_active = TRUE` and `effective_from <= as_of <= effective_until`), the lowest specificity rank wins; ties break by newest `effective_from DESC, id DESC`. If `is_eligible = FALSE` or no rule matches, the employee is ineligible.

---

## 2. Entitlement Renewal & Balance Calculation (`models/entitlement_model.py`)
- **Renewal Window:** Anchored at `policy.effective_from`, stepping by `policy.renewal_period_months` calendar months until `period_start <= as_of <= period_end`.
- **Historical Preservation:** `employee_entitlements.allocated_quantity` is recorded when the period is first created (`ON CONFLICT DO NOTHING`). Subsequent edits to `uniform_policies.maximum_quantity` do **not** retroactively alter existing `employee_entitlements` rows.
- **Allowance-Holding Request Statuses:** `Pending`, `Under Review`, `Approved`.
- **Consumed Statuses (in `entitlement_transactions`):** `Issued`, `Completed` (`ISSUE` ledger row).
- **Released Statuses:** `Rejected`, `Cancelled` (neither outstanding nor consumed).
- **Formula:**
  $$\text{remaining} = \max(\text{allocated\_quantity} - \text{net\_issued} - \text{outstanding\_requests},\ 0)$$
- **Exception Approvals:** Only an `Administrator` can approve `uniform_exception_requests`, which atomically increments `allocated_quantity` and logs `EXCEPTION_GRANT` (`idempotency_key = 'EXC-<id>'`).
