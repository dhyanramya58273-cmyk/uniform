# UniTrack 2.0 — Inventory Reconciliation Guide

## 1. Running Read-Only Reconciliation
```powershell
python manage_reservations.py reconcile
```
The service (`services/reconciliation_service.py:run_reconciliation_checks`) verifies 8 invariants without mutating data:
1. `inventory.reserved_quantity == SUM(Active stock_reservations.reserved_quantity)`.
2. Every `Active` reservation references an `Approved` request.
3. Every `Consumed` reservation references an `Issued` or `Completed` request.
4. `Released` and `Expired` reservations do not leave requests in `Approved`.
5. Zero negative `on_hand_quantity` or `reserved_quantity`.
6. Zero variants with `reserved_quantity > on_hand_quantity`.
7. `entitlement_transactions` (`ISSUE`) matches `Issued`/`Completed` requests with `entitlement_id`.
8. `inventory.on_hand_quantity` equals `SUM(inventory_transactions.delta)`.

## 2. Legacy Approved Requests Report
```powershell
python manage_reservations.py legacy-report
```
Lists pre-Phase-5 `Approved` requests lacking an `Active` reservation and whether sufficient stock exists to reserve them, without silently altering legacy records.
