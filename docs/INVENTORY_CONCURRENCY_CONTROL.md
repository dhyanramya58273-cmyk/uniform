# UniTrack 2.0 — Inventory Concurrency Control

## 1. Consistent Lock Acquisition Order
All Phase 5 stored procedures acquire `FOR UPDATE` row locks in a strict, deadlock-free hierarchy:
1. `uniform_requests`
2. `employee_entitlements` (when `entitlement_id` is linked)
3. `inventory`
4. `stock_reservations`

## 2. Concurrency & Idempotency Mechanisms
- **Competing Approvals:** `sp_approve_and_reserve_request` locks `inventory FOR UPDATE` and checks `(on_hand_quantity - reserved_quantity) >= qty` before inserting into `stock_reservations`. Only one concurrent approval for the last stock wins; the loser rolls back cleanly preserving `Pending` status.
- **Simultaneous Issue vs. Release:** Both `sp_issue_uniform_request` and `sp_release_stock_reservation` lock `uniform_requests` first, then `inventory` and `stock_reservations`. Whichever commits first transitions `reservation_status` from `Active`; the second sees `Consumed`/`Released` and aborts cleanly.
- **Concurrent Expiration Workers:** `expire_due_reservations()` selects candidate IDs with `FOR UPDATE SKIP LOCKED`, ensuring parallel workers never block each other or double-expire the same reservation.
- **Ledger Idempotency:** `inventory_transactions.idempotency_key` (`RESERVE-<req_id>`, `RELEASE-<res_id>`, `EXPIRE-<res_id>`, `ISSUE-INV-<req_id>`) and `entitlement_transactions.idempotency_key` (`ISSUE-<req_id>`) enforce database-level uniqueness.
