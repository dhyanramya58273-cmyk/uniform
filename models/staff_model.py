from datetime import date
from models import fetch_records
from models.entitlement_model import get_employee_entitlements_summary, get_exception_requests
from services.request_service import submit_eligible_request, transition_request_status


def _data(row, names):
    return {name: row[index] for index, name in enumerate(names)}


def _parse_iso_date(date_str):
    if not date_str:
        return None
    try:
        return date.fromisoformat(date_str.strip()).isoformat()
    except ValueError:
        return None


def get_staff_dashboard_stats(user_id):
    uid = int(user_id)
    total = fetch_records(
        "SELECT COUNT(*) FROM uniform_requests WHERE user_id = :id", {"id": uid}
    )[0][0]
    approved = fetch_records(
        "SELECT COUNT(*) FROM uniform_requests WHERE user_id = :id AND status = 'Approved'",
        {"id": uid},
    )[0][0]
    completed = fetch_records(
        "SELECT COUNT(*) FROM uniform_requests WHERE user_id = :id AND status = 'Completed'",
        {"id": uid},
    )[0][0]
    active = fetch_records(
        "SELECT COUNT(*) FROM uniform_requests WHERE user_id = :id AND status NOT IN ('Rejected', 'Completed', 'Cancelled')",
        {"id": uid},
    )[0][0]
    entitlements = get_employee_entitlements_summary(uid)
    exceptions = get_exception_requests(user_id=uid)
    return {
        "total_requests": total,
        "approved_requests": approved,
        "completed_requests": completed,
        "active_requests": active,
        "allocated_total": sum(e["allocated_quantity"] for e in entitlements),
        "issued_total": sum(e["issued_quantity"] for e in entitlements),
        "remaining_total": sum(e["remaining_quantity"] for e in entitlements),
        "outstanding_total": sum(e["outstanding_quantity"] for e in entitlements),
        "entitlements": entitlements,
        "replacement_requests": len(exceptions),
    }


def get_current_uniform_request_status(user_id):
    rows = fetch_records(
        """
        SELECT
            ur.id,
            COALESCE(ur.requested_product_name, p.product_name, u.uniform_name) AS uniform_name,
            COALESCE(ur.requested_size_label, so.size_label, u.size, '') AS size_label,
            COALESCE(ur.quantity_requested, 1) AS qty,
            ur.request_date,
            ur.status
        FROM uniform_requests ur
        LEFT JOIN uniform_variants v ON v.id = ur.variant_id
        LEFT JOIN uniform_products p ON p.id = v.product_id
        LEFT JOIN size_options so ON so.id = v.size_option_id
        LEFT JOIN uniforms u ON u.id = ur.uniform_id
        WHERE ur.user_id = :id
          AND ur.status IN ('Pending', 'Under Review', 'Approved', 'Issued')
        ORDER BY ur.request_date DESC, ur.id DESC
        """,
        {"id": int(user_id)},
    )
    result = []
    for row in rows:
        data = _data(row, ["id", "uniform_name", "size_label", "qty", "request_date", "status"])
        status = data["status"]
        display_name = (
            f"{data['uniform_name']} ({data['size_label']} x{data['qty']})"
            if data["size_label"]
            else data["uniform_name"]
        )
        result.append({
            "id": data["id"],
            "request_id": f"REQ-{data['id']:03d}",
            "uniform_name": display_name,
            "request_date": str(data["request_date"]),
            "status_label": status,
            "status_class": str(status).lower().replace(" ", "-"),
        })
    return result


def get_variant_options_for_request():
    rows = fetch_records(
        """
        SELECT
            v.id, p.product_name, so.size_label, v.colour, v.sku,
            (inv.on_hand_quantity - inv.reserved_quantity) AS available_qty
        FROM uniform_variants v
        JOIN uniform_products p ON p.id = v.product_id
        JOIN categories c ON c.id = p.category_id
        JOIN size_options so ON so.id = v.size_option_id
        JOIN inventory inv ON inv.variant_id = v.id
        WHERE p.active = TRUE AND c.active = TRUE AND v.active = TRUE
          AND (inv.on_hand_quantity - inv.reserved_quantity) > 0
        ORDER BY p.product_name ASC, so.sort_order ASC, v.colour ASC
        """
    )
    return [
        {
            "id": r[0],
            "product_name": r[1],
            "size_label": r[2],
            "colour": r[3],
            "sku": r[4],
            "available_qty": int(r[5]),
        }
        for r in rows
    ]


def create_variant_request(user_id, variant_id_raw, quantity_raw, request_reason, idempotency_key=None):
    return submit_eligible_request(
        user_id=user_id,
        variant_id_raw=variant_id_raw,
        quantity_raw=quantity_raw,
        request_reason=request_reason,
        idempotency_key=idempotency_key,
    )


def cancel_staff_request(request_id, user_id):
    return transition_request_status(request_id, "Cancelled", user_id, "Staff Member", "Cancelled by employee")


def get_staff_my_requests(user_id):
    rows = fetch_records(
        """
        SELECT
            ur.id,
            COALESCE(ur.requested_product_name, p.product_name, u.uniform_name) AS uniform_name,
            COALESCE(ur.requested_size_label, so.size_label, u.size, '') AS size_label,
            COALESCE(ur.requested_sku, v.sku, '') AS sku,
            COALESCE(ur.quantity_requested, 1) AS quantity_requested,
            ur.request_reason,
            ur.request_date,
            ur.status,
            ur.rejection_reason,
            sr.expires_at
        FROM uniform_requests ur
        LEFT JOIN uniform_variants v ON v.id = ur.variant_id
        LEFT JOIN uniform_products p ON p.id = v.product_id
        LEFT JOIN size_options so ON so.id = v.size_option_id
        LEFT JOIN uniforms u ON u.id = ur.uniform_id
        LEFT JOIN stock_reservations sr ON sr.request_id = ur.id AND sr.reservation_status = 'Active'
        WHERE ur.user_id = :id
        ORDER BY ur.request_date DESC, ur.id DESC
        """,
        {"id": int(user_id)},
    )
    result = []
    for row in rows:
        data = _data(
            row,
            ["id", "uniform_name", "size_label", "sku", "quantity_requested", "request_reason", "request_date", "status", "rejection_reason", "expires_at"],
        )
        status = data["status"]
        display_label = "Approved — stock reserved" if status == "Approved" else status
        display_name = (
            f"{data['uniform_name']} ({data['size_label']} x{data['quantity_requested']})"
            if data["size_label"]
            else data["uniform_name"]
        )
        result.append({
            "id": data["id"],
            "request_id": f"REQ-{data['id']:03d}",
            "uniform_name": display_name,
            "size_label": data["size_label"],
            "sku": data["sku"],
            "quantity_requested": data["quantity_requested"],
            "reason": data["request_reason"] or "",
            "request_reason": data["request_reason"] or "",
            "rejection_reason": data["rejection_reason"] or "",
            "request_date": str(data["request_date"]),
            "status_label": display_label,
            "status_class": str(status).lower().replace(" ", "-"),
            "expires_at": data["expires_at"].strftime("%Y-%m-%d %H:%M") if data["expires_at"] else "",
            "can_cancel": status in ("Pending", "Approved"),
        })
    return result


def get_staff_request_history(user_id, date_filter="", status_filter="all"):
    sql = """
        SELECT
            ur.id,
            COALESCE(ur.requested_product_name, p.product_name, u.uniform_name) AS uniform_name,
            COALESCE(ur.requested_size_label, so.size_label, u.size, '') AS size_label,
            COALESCE(ur.quantity_requested, 1) AS quantity_requested,
            ur.request_date,
            ur.issued_date,
            ur.status,
            ur.rejection_reason
        FROM uniform_requests ur
        LEFT JOIN uniform_variants v ON v.id = ur.variant_id
        LEFT JOIN uniform_products p ON p.id = v.product_id
        LEFT JOIN size_options so ON so.id = v.size_option_id
        LEFT JOIN uniforms u ON u.id = ur.uniform_id
        WHERE ur.user_id = :id
    """
    params = {"id": int(user_id)}
    parsed_date = _parse_iso_date(date_filter)
    if parsed_date:
        sql += " AND ur.request_date = :date_filter"
        params["date_filter"] = parsed_date
    if status_filter and status_filter.lower() != "all":
        sql += " AND ur.status = :status_filter"
        params["status_filter"] = status_filter
    sql += " ORDER BY ur.request_date DESC, ur.id DESC"
    rows = fetch_records(sql, params)
    result = []
    for row in rows:
        data = _data(row, ["id", "uniform_name", "size_label", "quantity_requested", "request_date", "issued_date", "status", "rejection_reason"])
        status = data["status"]
        display_name = (
            f"{data['uniform_name']} ({data['size_label']} x{data['quantity_requested']})"
            if data["size_label"]
            else data["uniform_name"]
        )
        result.append({
            "id": data["id"],
            "uniform_name": display_name,
            "request_date": str(data["request_date"]),
            "issued_date": str(data["issued_date"]) if data["issued_date"] else "—",
            "status_label": status,
            "status_class": str(status).lower().replace(" ", "-"),
            "rejection_reason": data["rejection_reason"] or "",
        })
    return result
