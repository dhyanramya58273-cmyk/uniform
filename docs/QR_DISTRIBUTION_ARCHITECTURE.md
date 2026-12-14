# UniTrack 2.0 — QR Distribution Architecture

## 1. Database Relationships

- `collection_passes.request_id` -> `uniform_requests(id)` (at most one `Active` row per request via `uq_one_active_pass_per_request`)
- `collection_passes.reservation_id` -> `stock_reservations(id)`
- `collection_passes.employee_id` -> `employees(id)`
- `distribution_receipts.request_id` -> `uniform_requests(id)` (`UNIQUE`, preventing duplicate receipts)
- `distribution_receipts.reservation_id` -> `stock_reservations(id)`
- `distribution_receipts.collection_pass_id` -> `collection_passes(id)` (nullable for `MANUAL_STATION` issuance)

## 2. QR Credential Lifecycle

1. **Generation:** Triggered only for `Approved` requests with an `Active`, unexpired `stock_reservations` row. Any prior `Active` pass for the request is atomically `Revoked` before inserting the new pass.
2. **Verification (Read-Only):** Supervisor scans QR, uploads QR PNG/JPEG, or enters the manual credential. Server hashes the token and validates pass status, expiry, employee active status, request status, and reservation match without modifying stock.
3. **Confirmed Atomic Issuance:** Supervisor clicks **Confirm Physical Issuance**, calling `sp_issue_uniform_request(request_id, supervisor_id, pass_id, method)`.
4. **Automatic Invalidation (ECA Triggers):** Reservation release/expiration, request cancellation/rejection/expiration, employee suspension/deactivation, or manual station issuance automatically marks active passes `Revoked` or `Expired`.

## 3. Lock Order & Transaction Boundaries

Inside `sp_issue_uniform_request`, locks are acquired in deterministic order:
1. `uniform_requests` (`FOR UPDATE`)
2. `employee_entitlements` (`FOR UPDATE`, if linked)
3. `inventory` (`FOR UPDATE`)
4. `stock_reservations` (`FOR UPDATE`)
5. `collection_passes` (`FOR UPDATE`, if QR pass provided)

All updates (reservation `Consumed`, pass `Consumed`/`Revoked`, request `Issued`, inventory deduction, `inventory_transactions`, `entitlement_transactions`, `distribution_receipts`, `uniform_history`) commit or roll back atomically.
