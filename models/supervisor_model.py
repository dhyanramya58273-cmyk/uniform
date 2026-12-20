from datetime import date
from models import fetch_records
from models.eligibility_model import resolve_employee_eligibility
from models.entitlement_model import calculate_entitlement_balance
from services.request_service import issue_approved_request, transition_request_status


def _row(row, mapping):
    return {name: row[index] for index, name in enumerate(mapping)}


def _parse_iso_date(date_str):
    if not date_str:
        return None
    try:
        return date.fromisoformat(date_str.strip()).isoformat()
    except ValueError:
        return None


def get_supervisor_dashboard_stats():
    (
        total, available, pending, under_review, approved_awaiting, active, lacking_stock,
        dept_demand, recently_issued,
    ) = fetch_records(
        """
        SELECT
            (SELECT COUNT(*) FROM uniform_variants),
            (SELECT COUNT(*)
               FROM uniform_variants v
               JOIN uniform_products p ON p.id = v.product_id
               JOIN inventory inv ON inv.variant_id = v.id
              WHERE p.active = TRUE AND v.active = TRUE
                AND (inv.on_hand_quantity - inv.reserved_quantity) > 0),
            (SELECT COUNT(*) FROM uniform_requests WHERE status = 'Pending'),
            (SELECT COUNT(*) FROM uniform_requests WHERE status = 'Under Review'),
            (SELECT COUNT(*) FROM uniform_requests WHERE status = 'Approved'),
            (SELECT COUNT(*) FROM uniform_requests WHERE status NOT IN ('Rejected', 'Completed', 'Cancelled')),
            (SELECT COUNT(*)
               FROM uniform_requests ur
               JOIN inventory inv ON inv.variant_id = ur.variant_id
              WHERE ur.status = 'Approved'
                AND (inv.on_hand_quantity - inv.reserved_quantity) < COALESCE(ur.quantity_requested, 1)),
            -- Chart/list data folded into the same round trip (JSON row arrays).
            (SELECT COALESCE(json_agg(json_build_array(x.dept, x.cnt) ORDER BY x.cnt DESC, x.dept ASC), '[]')
               FROM (SELECT COALESCE(d.department_name, 'Unassigned') AS dept, COUNT(ur.id) AS cnt
                       FROM uniform_requests ur
                       LEFT JOIN employees e ON e.user_id = ur.user_id
                       LEFT JOIN departments d ON d.id = e.department_id
                      GROUP BY COALESCE(d.department_name, 'Unassigned')) x),
            (SELECT COALESCE(json_agg(json_build_array(x.id, x.uname, x.sname, x.issued_date) ORDER BY x.rn), '[]')
               FROM (SELECT ur.id, COALESCE(ur.requested_product_name, p.product_name, u.uniform_name) AS uname,
                            s.name AS sname, ur.issued_date,
                            ROW_NUMBER() OVER (ORDER BY ur.issued_date DESC NULLS LAST, ur.id DESC) AS rn
                       FROM uniform_requests ur
                       JOIN users s ON s.id = ur.user_id
                       LEFT JOIN uniform_variants v ON v.id = ur.variant_id
                       LEFT JOIN uniform_products p ON p.id = v.product_id
                       LEFT JOIN uniforms u ON u.id = ur.uniform_id
                      WHERE ur.status IN ('Issued', 'Completed')
                      ORDER BY ur.issued_date DESC NULLS LAST, ur.id DESC
                      LIMIT 5) x)
        """
    )[0]
    return {
        "total_uniforms": total,
        "available_uniforms": available,
        "pending_requests": pending,
        "under_review_requests": under_review,
        "approved_awaiting_issue": approved_awaiting,
        "active_requests": active,
        "approved_lacking_stock": lacking_stock,
        "department_demand": [{"department_name": r[0], "request_count": int(r[1])} for r in dept_demand],
        "recently_issued": [
            {"request_id": f"REQ-{r[0]:03d}", "uniform_name": r[1], "staff_name": r[2], "issued_date": str(r[3] or "—")}
            for r in recently_issued
        ],
    }


def get_recent_uniform_requests(limit=5):
    limit_val = max(int(limit), 1)
    rows = fetch_records(
        """
        SELECT
            ur.id,
            COALESCE(ur.requested_product_name, p.product_name, u.uniform_name) AS uniform_name,
            COALESCE(ur.requested_size_label, so.size_label, u.size, '') AS size_label,
            COALESCE(ur.quantity_requested, 1) AS qty,
            s.name,
            ur.request_date,
            ur.status
        FROM uniform_requests ur
        JOIN users s ON ur.user_id = s.id
        LEFT JOIN uniform_variants v ON v.id = ur.variant_id
        LEFT JOIN uniform_products p ON p.id = v.product_id
        LEFT JOIN size_options so ON so.id = v.size_option_id
        LEFT JOIN uniforms u ON u.id = ur.uniform_id
        ORDER BY ur.request_date DESC, ur.id DESC
        LIMIT :lim
        """,
        {"lim": limit_val},
    )
    result = []
    for row in rows:
        data = _row(row, ["request_id_raw", "uniform_name", "size_label", "qty", "staff_name", "request_date", "status"])
        status = data["status"]
        display_name = (
            f"{data['uniform_name']} ({data['size_label']} x{data['qty']})"
            if data["size_label"]
            else data["uniform_name"]
        )
        result.append({
            "request_id": f"REQ-{data['request_id_raw']:03d}",
            "uniform_name": display_name,
            "staff_name": data["staff_name"],
            "request_date": str(data["request_date"]),
            "status_label": status,
            "status_class": str(status).lower().replace(" ", "-"),
        })
    return result


def get_supervisor_requests_list(department_id="", date_filter="", category_id="", status_filter=""):
    sql = """
        SELECT
            ur.id, ur.user_id,
            COALESCE(ur.requested_product_name, p.product_name, u.uniform_name) AS product_name,
            COALESCE(ur.requested_size_label, so.size_label, u.size, '') AS size_label,
            COALESCE(ur.requested_sku, v.sku, '') AS sku,
            COALESCE(ur.quantity_requested, 1) AS qty,
            s.name, COALESCE(e.employee_code, s.employee_id, '—') AS emp_code,
            COALESCE(d.department_name, 'Unassigned') AS dept_name,
            COALESCE(des.designation_name, 'Unassigned') AS desig_name,
            ur.request_reason, ur.request_date, ur.status,
            COALESCE(inv.on_hand_quantity - inv.reserved_quantity, u.quantity, 0) AS stock_avail,
            p.id AS product_id, p.category_id, ur.entitlement_id
        FROM uniform_requests ur
        JOIN users s ON ur.user_id = s.id
        LEFT JOIN employees e ON e.user_id = ur.user_id
        LEFT JOIN departments d ON d.id = e.department_id
        LEFT JOIN designations des ON des.id = e.designation_id
        LEFT JOIN uniform_variants v ON v.id = ur.variant_id
        LEFT JOIN uniform_products p ON p.id = v.product_id
        LEFT JOIN size_options so ON so.id = v.size_option_id
        LEFT JOIN inventory inv ON inv.variant_id = v.id
        LEFT JOIN uniforms u ON u.id = ur.uniform_id
        WHERE 1=1
    """
    params = {}
    if department_id:
        try:
            params["did"] = int(department_id)
            sql += " AND e.department_id = :did"
        except (TypeError, ValueError):
            pass
    parsed_date = _parse_iso_date(date_filter)
    if parsed_date:
        params["rdate"] = parsed_date
        sql += " AND ur.request_date = :rdate"
    if category_id:
        try:
            params["cid"] = int(category_id)
            sql += " AND p.category_id = :cid"
        except (TypeError, ValueError):
            pass
    if status_filter and status_filter.lower() != "all":
        params["st"] = status_filter
        sql += " AND ur.status = :st"

    sql += " ORDER BY ur.request_date DESC, ur.id DESC"
    rows = fetch_records(sql, params)
    result = []
    for r in rows:
        status = r[12]
        elig_label = "Legacy"
        if r[14] is not None and r[15] is not None:
            elig = resolve_employee_eligibility(r[1], r[14], r[15])
            elig_label = "Eligible" if elig["eligible"] else "Ineligible"
        ent_rem = "—"
        if r[16] is not None:
            bal = calculate_entitlement_balance(r[16])
            if bal:
                ent_rem = f"{bal['remaining_quantity']} / {bal['allocated_quantity']}"

        display_name = f"{r[2]} ({r[3]} x{r[5]})" if r[3] else r[2]
        result.append({
            "id": r[0],
            "request_id": f"REQ-{r[0]:03d}",
            "uniform_name": display_name,
            "product_name": r[2],
            "size_label": r[3],
            "sku": r[4],
            "quantity_requested": int(r[5]),
            "staff_name": r[6],
            "employee_code": r[7],
            "department_name": r[8],
            "designation_name": r[9],
            "reason": r[10] or "",
            "request_reason": r[10] or "",
            "request_date": str(r[11]),
            "status": status,
            "status_label": status,
            "status_class": str(status).lower().replace(" ", "-"),
            "stock_available": int(r[13]),
            "eligibility_status": elig_label,
            "entitlement_balance": ent_rem,
            "can_review": status == "Pending",
            "can_approve_reject": status in ("Pending", "Under Review"),
            "is_pending": status in ("Pending", "Under Review"),
        })
    return result


def review_uniform_request(request_id, performed_by=None):
    return transition_request_status(request_id, "Under Review", performed_by, "Store Supervisor", "Moved to Under Review")


def approve_uniform_request(request_id, performed_by=None):
    return transition_request_status(request_id, "Approved", performed_by, "Store Supervisor", "Approved by Store Supervisor")


def reject_uniform_request(request_id, performed_by=None, reason=""):
    return transition_request_status(request_id, "Rejected", performed_by, "Store Supervisor", reason)


def get_uniform_processing_list():
    rows = fetch_records(
        """
        SELECT
            ur.id,
            COALESCE(ur.requested_product_name, p.product_name, u.uniform_name) AS uniform_name,
            COALESCE(ur.requested_size_label, so.size_label, u.size, '') AS size_label,
            COALESCE(ur.quantity_requested, 1) AS qty_req,
            s.name,
            COALESCE(inv.on_hand_quantity - inv.reserved_quantity, u.quantity, 0) AS available_qty,
            ur.issued_date,
            ur.status
        FROM uniform_requests ur
        JOIN users s ON ur.user_id = s.id
        LEFT JOIN uniform_variants v ON v.id = ur.variant_id
        LEFT JOIN uniform_products p ON p.id = v.product_id
        LEFT JOIN size_options so ON so.id = v.size_option_id
        LEFT JOIN inventory inv ON inv.variant_id = v.id
        LEFT JOIN uniforms u ON u.id = ur.uniform_id
        WHERE ur.status IN ('Approved', 'Issued')
        ORDER BY ur.request_date DESC, ur.id ASC
        """
    )
    result = []
    for row in rows:
        data = _row(row, ["id", "uniform_name", "size_label", "qty_req", "staff_name", "quantity", "issued_date", "status"])
        status = data["status"]
        display_name = (
            f"{data['uniform_name']} ({data['size_label']} x{data['qty_req']})"
            if data["size_label"]
            else data["uniform_name"]
        )
        result.append({
            "id": data["id"],
            "request_id": f"REQ-{data['id']:03d}",
            "uniform_name": display_name,
            "staff_name": data["staff_name"],
            "quantity": data["quantity"],
            "issued_date": str(data["issued_date"]) if data["issued_date"] else "—",
            "status": status,
            "status_label": status,
            "status_class": str(status).lower().replace(" ", "-"),
            "is_approved": status == "Approved",
            "is_issued": status == "Issued",
        })
    return result


def issue_uniform_request(request_id, performed_by=None):
    return issue_approved_request(request_id, supervisor_user_id=performed_by)


def complete_uniform_request(request_id, performed_by=None):
    return transition_request_status(request_id, "Completed", performed_by, "Store Supervisor", "Distribution completed")


def get_supervisor_request_history(date_filter="", status_filter="all"):
    sql = """
        SELECT
            ur.id,
            COALESCE(ur.requested_product_name, p.product_name, u.uniform_name) AS uniform_name,
            COALESCE(ur.requested_size_label, so.size_label, u.size, '') AS size_label,
            COALESCE(ur.quantity_requested, 1) AS qty,
            s.name,
            ur.request_date,
            ur.issued_date,
            ur.status
        FROM uniform_requests ur
        JOIN users s ON ur.user_id = s.id
        LEFT JOIN uniform_variants v ON v.id = ur.variant_id
        LEFT JOIN uniform_products p ON p.id = v.product_id
        LEFT JOIN size_options so ON so.id = v.size_option_id
        LEFT JOIN uniforms u ON u.id = ur.uniform_id
        WHERE 1=1
    """
    params = {}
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
        data = _row(row, ["id", "uniform_name", "size_label", "qty", "staff_name", "request_date", "issued_date", "status"])
        status = data["status"]
        display_name = (
            f"{data['uniform_name']} ({data['size_label']} x{data['qty']})"
            if data["size_label"]
            else data["uniform_name"]
        )
        result.append({
            "id": data["id"],
            "uniform_name": display_name,
            "staff_name": data["staff_name"],
            "request_date": str(data["request_date"]),
            "issued_date": str(data["issued_date"]) if data["issued_date"] else "—",
            "status_label": status,
            "status_class": str(status).lower().replace(" ", "-"),
        })
    return result
