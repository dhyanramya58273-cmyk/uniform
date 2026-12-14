# UniTrack 2.0 — Request State Machine & Transaction Boundaries

**Authoritative Service:** `services/request_service.py`

---

## 1. Status Transition Matrix

| Current Status | Allowed Next Status | Authorized Role | Requirements / Side Effects |
| :--- | :--- | :--- | :--- |
| `New` | `Pending` | `Staff Member` / `Employee` | Locks `employee_entitlements FOR UPDATE`; checks eligibility, stock, idempotency, remaining allowance; logs `request_status_history`. |
| `Pending` | `Under Review` | `Store Supervisor` | Locks `uniform_requests FOR UPDATE`; logs `request_status_history`. |
| `Pending` | `Approved` | `Store Supervisor` | Revalidates eligibility; logs `request_status_history` (does **not** reserve physical stock). |
| `Pending` | `Rejected` | `Store Supervisor` | Requires non-empty `rejection_reason`; releases outstanding allowance claim; logs `request_status_history`. |
| `Pending` | `Cancelled` | Request Owner (`Staff Member`) | Owner-only; releases outstanding allowance claim; logs `request_status_history`. |
| `Under Review` | `Approved` | `Store Supervisor` | Revalidates eligibility; logs `request_status_history`. |
| `Under Review` | `Rejected` | `Store Supervisor` | Requires non-empty `rejection_reason`; releases outstanding allowance claim. |
| `Approved` | `Issued` | `Store Supervisor` | Atomic issuance (`issue_approved_request`); deducts stock & logs `entitlement_transactions`. |
| `Approved` | `Rejected` | `Store Supervisor` | Requires non-empty `rejection_reason`; releases outstanding allowance claim. |
| `Issued` | `Completed` | `Store Supervisor` | Marks distribution completed; logs `request_status_history`. |
| `Completed`, `Rejected`, `Cancelled` | *(Terminal)* | — | No further transitions permitted. |

---

## 2. Atomic Issuance Lock Order & Transaction Boundary
`issue_approved_request()` acquires row-level locks in a fixed, deadlock-safe order:
1. `uniform_requests` (`FOR UPDATE`) — verifies `status == 'Approved'`.
2. `employee_entitlements` (`FOR UPDATE`, if `entitlement_id` set) — checks `entitlement_transactions.idempotency_key = 'ISSUE-<id>'` is absent.
3. `inventory` (`FOR UPDATE`) — verifies `(on_hand_quantity - reserved_quantity) >= quantity_requested`.

Within the same database transaction:
- Updates `uniform_requests` (`status = 'Issued'`, `issued_date = CURRENT_DATE`)
- Updates `inventory` (`on_hand_quantity = on_hand_quantity - qty`)
- Inserts `inventory_transactions` (`ISSUE`)
- Inserts `entitlement_transactions` (`ISSUE`, `idempotency_key = 'ISSUE-<id>'`)
- Inserts `request_status_history` (`Approved -> Issued`)
- Any exception rolls back all 5 writes atomically.
