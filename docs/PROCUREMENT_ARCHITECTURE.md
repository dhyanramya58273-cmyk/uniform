# UniTrack 2.0 — Procurement & Supplier Architecture

## 1. Entity Relationships

- `suppliers (1) -> (N) supplier_products -> (1) uniform_variants` (`UNIQUE (supplier_id, uniform_variant_id)`, `NUMERIC(12,2)` INR pricing).
- `suppliers (1) -> (N) purchase_orders (1) -> (N) purchase_order_items -> (1) uniform_variants`.
- `purchase_orders (1) -> (N) goods_receipts (1) -> (N) goods_receipt_items -> (1) purchase_order_items`.

## 2. Purchase Order State Machine

```
Draft -> Pending Approval -> Approved -> Ordered -> Partially Received -> Received
  |            |                |
  +------------+----------------+--> Cancelled
```

- **Store Manager** creates `Draft`, submits `Pending Approval`, marks `Ordered`, and records `goods_receipts`.
- **Administrator** approves (`Approved`) or cancels (`Cancelled`).
- Stock is **never** modified on `Draft`, `Pending Approval`, `Approved`, or `Ordered`.
- `services/reorder_service.py` sums `(ordered_quantity - received_quantity)` for `Approved`/`Ordered`/`Partially Received` POs as `incoming_quantity` to avoid double-counting shortages.
