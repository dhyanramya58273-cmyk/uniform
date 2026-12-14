# UniTrack 2.0 — Stock Reservation Architecture

## 1. Reservation State Machine (`stock_reservations`)
- **`Active`**: Created atomically by `sp_approve_and_reserve_request` on supervisor approval (`inventory.reserved_quantity += qty`, `uniform_requests.status = 'Approved'`).
- **`Consumed`**: Transitioned atomically by `sp_issue_uniform_request` (`inventory.on_hand_quantity -= qty`, `inventory.reserved_quantity -= qty`, `uniform_requests.status = 'Issued'`, `entitlement_transactions` `ISSUE`).
- **`Released`**: Transitioned by `sp_release_stock_reservation` on cancellation/rejection/manual release (`inventory.reserved_quantity -= qty`, `on_hand_quantity` unchanged, entitlement untouched).
- **`Expired`**: Transitioned by `sp_expire_stock_reservation` when `expires_at <= CURRENT_TIMESTAMP` (`inventory.reserved_quantity -= qty`, `uniform_requests.status = 'Expired'`, outstanding entitlement claim released).

## 2. Inventory Accounting Rules
- **Available Stock:** `on_hand_quantity - reserved_quantity`.
- `RESERVE` (`delta = 0`, `reserved_delta = +qty`): increases `reserved_quantity`, decreases `available_quantity`.
- `RELEASE` / `EXPIRE` (`delta = 0`, `reserved_delta = -qty`): decreases `reserved_quantity`, increases `available_quantity`.
- `ISSUE` (`delta = -qty`, `reserved_delta = -qty`): decreases both `on_hand_quantity` and `reserved_quantity`; `available_quantity` remains unchanged.
- `RESTOCK` (`delta = +qty`, `reserved_delta = 0`): increases `on_hand_quantity` and `available_quantity`.
- `ADJUSTMENT` (`delta = +/-qty`): cannot reduce `on_hand_quantity` below `reserved_quantity`.
