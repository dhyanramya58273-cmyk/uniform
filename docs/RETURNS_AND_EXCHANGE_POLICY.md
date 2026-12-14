# UniTrack 2.0 — Returns, Quarantine & Size Exchange Policy

## 1. Return Lifecycle & Condition Classification

```
Requested -> Approved -> Received -> Completed (via Inspection)
    |
    +--> Rejected
```

- Submitting a return validates original issuance ownership and cumulative return quantity without changing stock.
- `sp_complete_return_inspection` classifies the item:
  - **Reusable:** Restores `inventory.on_hand_quantity` and logs `EMPLOYEE_RETURN`.
  - **Requires inspection or cleaning / Damaged / Disposal required:** Inserts an `inventory_quarantine` record (excluded from `inventory.on_hand_quantity`) and logs `QUARANTINE_IN`.
  - Quarantined items require `sp_quarantine_disposition` (`RELEASE` -> `QUARANTINE_RELEASE`, or `DISPOSE` -> `DISPOSAL`).
- **Entitlement Credit Policy:** Configurable in `/admin/procurement` (`allow_entitlement_credit_on_return = FALSE` by default).

## 2. Size Exchange Workflow

- Employees request an exchange referencing an accepted return and a replacement variant of the same product (unless `allow_cross_product_exchange` is enabled).
- `sp_approve_exchange` checks available stock:
  - If sufficient: creates an `Active` row in `stock_reservations` (`exchange_id`) and sets `Approved` / `Reserved`.
  - If insufficient: sets `Awaiting Stock`.
- `sp_issue_exchange` atomically deducts `on_hand_quantity` and `reserved_quantity`, marks the reservation `Consumed`, logs `EXCHANGE_ISSUE`, and **never** consumes a second standard employee entitlement.
