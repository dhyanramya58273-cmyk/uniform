from models import fetch_records


def run_reconciliation_checks():
    """Read-only reconciliation across inventory, stock_reservations, uniform_requests, and entitlement_transactions."""
    discrepancies = []

    # 1. inventory.reserved_quantity == SUM(Active stock_reservations.reserved_quantity)
    mismatched_reserved = fetch_records(
        """
        SELECT inv.id, inv.variant_id, inv.reserved_quantity,
               COALESCE(SUM(sr.reserved_quantity) FILTER (WHERE sr.reservation_status = 'Active'), 0) AS active_sum
        FROM inventory inv
        LEFT JOIN stock_reservations sr ON sr.inventory_id = inv.id
        GROUP BY inv.id, inv.variant_id, inv.reserved_quantity
        HAVING inv.reserved_quantity <> COALESCE(SUM(sr.reserved_quantity) FILTER (WHERE sr.reservation_status = 'Active'), 0)
        """
    )
    for r in mismatched_reserved:
        discrepancies.append({
            "check": "Reserved quantity vs Active reservations",
            "entity": f"inventory:{r[0]} (variant:{r[1]})",
            "detail": f"inventory.reserved_quantity={r[2]} != active_reservations_sum={r[3]}",
        })

    # 2. Every Active reservation references an Approved request
    bad_active = fetch_records(
        """
        SELECT sr.id, sr.request_id, ur.status
        FROM stock_reservations sr
        JOIN uniform_requests ur ON ur.id = sr.request_id
        WHERE sr.reservation_status = 'Active' AND ur.status <> 'Approved'
        """
    )
    for r in bad_active:
        discrepancies.append({
            "check": "Active reservation request status",
            "entity": f"reservation:{r[0]} (request:{r[1]})",
            "detail": f"Active reservation linked to request in status '{r[2]}' instead of 'Approved'",
        })

    # 3. Every Consumed reservation references an Issued or Completed request
    bad_consumed = fetch_records(
        """
        SELECT sr.id, sr.request_id, ur.status
        FROM stock_reservations sr
        JOIN uniform_requests ur ON ur.id = sr.request_id
        WHERE sr.reservation_status = 'Consumed' AND ur.status NOT IN ('Issued', 'Completed')
        """
    )
    for r in bad_consumed:
        discrepancies.append({
            "check": "Consumed reservation request status",
            "entity": f"reservation:{r[0]} (request:{r[1]})",
            "detail": f"Consumed reservation linked to request in status '{r[2]}'",
        })

    # 4. Released/Expired reservations must not leave request in Approved
    bad_released = fetch_records(
        """
        SELECT sr.id, sr.request_id, sr.reservation_status, ur.status
        FROM stock_reservations sr
        JOIN uniform_requests ur ON ur.id = sr.request_id
        WHERE sr.reservation_status IN ('Released', 'Expired') AND ur.status = 'Approved'
        """
    )
    for r in bad_released:
        discrepancies.append({
            "check": "Released/Expired reservation request status",
            "entity": f"reservation:{r[0]} (request:{r[1]})",
            "detail": f"Reservation is '{r[2]}' while request is still 'Approved'",
        })

    # 5 & 6. Negative quantities or reserved > on_hand
    bad_bounds = fetch_records(
        """
        SELECT id, variant_id, on_hand_quantity, reserved_quantity
        FROM inventory
        WHERE on_hand_quantity < 0 OR reserved_quantity < 0 OR reserved_quantity > on_hand_quantity
        """
    )
    for r in bad_bounds:
        discrepancies.append({
            "check": "Inventory quantity bounds",
            "entity": f"inventory:{r[0]} (variant:{r[1]})",
            "detail": f"on_hand={r[2]}, reserved={r[3]}",
        })

    # 7. Entitlement consumption agrees with issued/completed requests having entitlement_id
    ent_mismatch = fetch_records(
        """
        SELECT ur.id, COALESCE(ur.quantity_requested, 1) AS qty_req,
               COALESCE(SUM(et.quantity), 0) AS ledger_qty
        FROM uniform_requests ur
        LEFT JOIN entitlement_transactions et
          ON et.request_id = ur.id AND et.transaction_type = 'ISSUE'
        WHERE ur.entitlement_id IS NOT NULL
          AND ur.status IN ('Issued', 'Completed')
        GROUP BY ur.id, ur.quantity_requested
        HAVING COALESCE(ur.quantity_requested, 1) <> COALESCE(SUM(et.quantity), 0)
        """
    )
    for r in ent_mismatch:
        discrepancies.append({
            "check": "Entitlement consumption vs Issuance",
            "entity": f"request:{r[0]}",
            "detail": f"requested={r[1]} != entitlement_ledger={r[2]}",
        })

    # 8. Physical inventory matches sum of inventory_transactions.delta
    ledger_mismatch = fetch_records(
        """
        SELECT inv.id, inv.variant_id, inv.on_hand_quantity, COALESCE(SUM(it.delta), 0) AS ledger_sum
        FROM inventory inv
        LEFT JOIN inventory_transactions it ON it.variant_id = inv.variant_id
        GROUP BY inv.id, inv.variant_id, inv.on_hand_quantity
        HAVING inv.on_hand_quantity <> COALESCE(SUM(it.delta), 0)
        """
    )
    for r in ledger_mismatch:
        discrepancies.append({
            "check": "Physical stock vs Inventory ledger",
            "entity": f"inventory:{r[0]} (variant:{r[1]})",
            "detail": f"on_hand={r[2]} != ledger_delta_sum={r[3]}",
        })

    return {
        "healthy": len(discrepancies) == 0,
        "discrepancy_count": len(discrepancies),
        "discrepancies": discrepancies,
    }


def get_legacy_approved_requests_report():
    """Identify pre-Phase-5 Approved requests that lack an Active stock_reservations row."""
    rows = fetch_records(
        """
        SELECT
            ur.id, ur.variant_id, COALESCE(ur.quantity_requested, 1) AS qty_req,
            COALESCE(inv.on_hand_quantity - inv.reserved_quantity, 0) AS avail_qty,
            COALESCE(ur.requested_product_name, 'Legacy') AS product_name
        FROM uniform_requests ur
        LEFT JOIN inventory inv ON inv.variant_id = ur.variant_id
        WHERE ur.status = 'Approved'
          AND NOT EXISTS (
              SELECT 1 FROM stock_reservations sr
              WHERE sr.request_id = ur.id AND sr.reservation_status = 'Active'
          )
        ORDER BY ur.id ASC
        """
    )
    return [
        {
            "request_id": r[0],
            "variant_id": r[1],
            "quantity_requested": int(r[2]),
            "available_stock": int(r[3]),
            "sufficient_to_reserve": int(r[3]) >= int(r[2]) and r[1] is not None,
            "product_name": r[4],
        }
        for r in rows
    ]
