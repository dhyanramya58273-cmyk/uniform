from datetime import date, timedelta
from models import fetch_records


def calculate_reorder_recommendations():
    """
    Intelligent Reorder Point formula (deterministic, non-ML):
      Reorder point = Average daily consumption * Lead time (days) + Safety stock
    - Average daily consumption uses ONLY verified ISSUE transactions (never RESERVE/RELEASE/cancelled).
    - Includes zero-demand days within the observed lookback window.
    - Falls back to static reorder_level when observed window < 7 days or zero ISSUE history exists.
    """
    rows = fetch_records(
        """
        SELECT
            inv.id AS inventory_id,
            v.id AS variant_id,
            v.sku,
            p.product_name,
            c.name AS category_name,
            so.size_label,
            v.colour,
            inv.on_hand_quantity,
            inv.reserved_quantity,
            (inv.on_hand_quantity - inv.reserved_quantity) AS available_quantity,
            inv.reorder_level,
            inv.lead_time_days,
            inv.safety_stock,
            inv.lookback_days,
            inv.target_stock_level
        FROM inventory inv
        JOIN uniform_variants v ON v.id = inv.variant_id
        JOIN uniform_products p ON p.id = v.product_id
        JOIN categories c ON c.id = p.category_id
        JOIN size_options so ON so.id = v.size_option_id
        WHERE p.active = TRUE AND v.active = TRUE
        ORDER BY p.product_name ASC, so.sort_order ASC
        """
    )

    today = date.today()
    recommendations = []
    for r in rows:
        vid = r[1]
        avail = int(r[9])
        static_threshold = int(r[10])
        lead_time = int(r[11])
        safety_stock = int(r[12])
        lookback_days = int(r[13])
        target_level = int(r[14]) if r[14] is not None else None

        window_start = today - timedelta(days=lookback_days - 1)
        tx_row = fetch_records(
            """
            SELECT
                COALESCE(SUM(ABS(delta)), 0) AS total_issued,
                MIN(created_at::date) AS first_issue_date,
                COUNT(*) AS issue_events
            FROM inventory_transactions
            WHERE variant_id = :vid
              AND transaction_type = 'ISSUE'
              AND created_at::date >= :wstart
            """,
            {"vid": vid, "wstart": window_start.isoformat()},
        )[0]

        total_issued = int(tx_row[0])
        first_date = tx_row[1]
        issue_events = int(tx_row[2])

        if issue_events == 0 or first_date is None:
            used_static = True
            avg_daily = 0.0
            rec_rop = float(static_threshold)
            explanation = "Insufficient consumption history — using configured static reorder threshold."
        else:
            observed_days = min(lookback_days, max((today - first_date).days + 1, 1))
            if observed_days < 7:
                used_static = True
                avg_daily = round(total_issued / observed_days, 4)
                rec_rop = float(static_threshold)
                explanation = (
                    f"Only {observed_days} day(s) of issuance history (<7 days) — "
                    f"using static reorder threshold ({static_threshold})."
                )
            else:
                used_static = False
                avg_daily = round(total_issued / observed_days, 4)
                rec_rop = round((avg_daily * lead_time) + safety_stock, 2)
                explanation = (
                    f"{total_issued} unit(s) issued over {observed_days} days "
                    f"(avg {avg_daily}/day × {lead_time}d lead + {safety_stock} safety)."
                )

        incoming_qty = 0
        has_po_tbl = bool(
            fetch_records(
                "SELECT 1 FROM information_schema.tables WHERE table_schema='public' AND table_name='purchase_orders'"
            )
        )
        if has_po_tbl:
            inc_row = fetch_records(
                """
                SELECT COALESCE(SUM(poi.ordered_quantity - poi.received_quantity), 0)
                FROM purchase_order_items poi
                JOIN purchase_orders po ON po.id = poi.purchase_order_id
                WHERE poi.uniform_variant_id = :vid
                  AND po.status IN ('Approved', 'Ordered', 'Partially Received')
                """,
                {"vid": vid},
            )
            incoming_qty = int(inc_row[0][0] or 0)

        effective_avail = avail + incoming_qty
        needs_reorder = effective_avail <= rec_rop
        suggested_replenish = None
        if target_level is not None and needs_reorder:
            suggested_replenish = max(target_level - effective_avail, 0)

        recommendations.append({
            "variant_id": vid,
            "sku": r[2],
            "product_name": r[3],
            "category_name": r[4],
            "size_label": r[5],
            "colour": r[6],
            "on_hand_quantity": int(r[7]),
            "reserved_quantity": int(r[8]),
            "available_quantity": avail,
            "incoming_quantity": incoming_qty,
            "static_threshold": static_threshold,
            "lead_time_days": lead_time,
            "safety_stock": safety_stock,
            "lookback_days": lookback_days,
            "target_stock_level": target_level,
            "avg_daily_consumption": avg_daily,
            "recommended_reorder_point": rec_rop,
            "used_static_fallback": used_static,
            "needs_reorder": needs_reorder,
            "suggested_replenishment": suggested_replenish,
            "explanation": explanation,
        })
    return recommendations
