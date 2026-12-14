# UniTrack 2.0 — Phase 3 Database Schema

**Migration:** `database/migrations/003_phase3_uniform_eligibility.sql`  
**Rollback:** `database/migrations/003_phase3_rollback.sql`

---

## 1. Entity-Relationship Diagram

```mermaid
erDiagram
    categories ||--o{ uniform_policies : "governs"
    uniform_policies ||--o{ department_uniform_eligibility : "assigned via"
    departments ||--o{ department_uniform_eligibility : "scopes"
    designations ||--o{ department_uniform_eligibility : "overrides"
    uniform_products ||--o{ department_uniform_eligibility : "targets"
    employees ||--o{ employee_entitlements : "holds"
    uniform_policies ||--o{ employee_entitlements : "defines period"
    employee_entitlements ||--o{ entitlement_transactions : "consumes"
    uniform_requests ||--o{ entitlement_transactions : "records issue"
    uniform_requests ||--o{ request_status_history : "audits"
    employees ||--o{ uniform_exception_requests : "submits"
    uniform_variants ||--o{ uniform_exception_requests : "for variant"
```

---

## 2. Key Tables & Constraints

- **`uniform_policies`**: `maximum_quantity > 0`, `renewal_period_months > 0`, `effective_until >= effective_from`.
- **`department_uniform_eligibility`**: Composite FK `(designation_id, department_id) REFERENCES designations(id, department_id)`, unique rule index on `(department_id, policy_id, COALESCE(designation_id, 0), COALESCE(product_id, 0))`.
- **`employee_entitlements`**: `allocated_quantity >= 0`, `period_end >= period_start`, `UNIQUE (employee_id, policy_id, period_start)`.
- **`entitlement_transactions`**: Append-only ledger (`ISSUE`, `ADJUSTMENT`, `REVERSAL`, `EXCEPTION_GRANT`) with `UNIQUE (idempotency_key)` preventing duplicate allowance deduction.
- **`request_status_history`**: Records `previous_status`, `new_status`, `changed_by`, `remarks`, `changed_at` for every transition.
- **`uniform_exception_requests`**: Supports 6 exception types; `status IN ('Pending', 'Approved', 'Rejected')`.
- **`uniform_requests` extensions**: `entitlement_id`, `policy_id`, `idempotency_key` (`UNIQUE`), `rejection_reason`, `updated_at`, plus `uq_active_user_variant_request` covering `('Pending', 'Under Review', 'Approved')`.

---

## 3. Migration & Rollback Limitations
- `003_phase3_rollback.sql` preserves all Phase 1, Phase 2, and legacy tables/records.
- **Limitation:** Rolling back Phase 3 drops `uniform_policies`, `department_uniform_eligibility`, `employee_entitlements`, `entitlement_transactions`, `request_status_history`, and `uniform_exception_requests`; take a `pg_dump` snapshot first if post-Phase-3 audit records must be retained.
