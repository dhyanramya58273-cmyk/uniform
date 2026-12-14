# UniTrack 2.0 — Goods Receiving Workflow

1. Store Manager opens `/supervisor/procurement` and selects an `Approved`, `Ordered`, or `Partially Received` purchase order.
2. For each line item, enter `delivered_quantity`, `accepted_quantity`, `rejected_quantity`, and optional `inspection_notes`.
3. `sp_receive_purchase_order_item` atomically:
   - Enforces `delivered_quantity = accepted_quantity + rejected_quantity`.
   - Locks `purchase_order_items`, `purchase_orders`, and `inventory` (`FOR UPDATE`).
   - Rejects over-receiving (`received_quantity + accepted_quantity > ordered_quantity`).
   - Increases `inventory.on_hand_quantity` **only** by `accepted_quantity` (rejected units are preserved in `goods_receipt_items` and excluded from usable stock).
   - Inserts a `PROCUREMENT_RECEIPT` movement into `inventory_transactions`.
   - Updates PO status to `Partially Received` or `Received`.
