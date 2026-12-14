import calendar
from datetime import date, timedelta
from sqlalchemy import text
from models import db, fetch_records


EXCEPTION_TYPES = (
    "Damaged uniform",
    "Incorrect size",
    "Lost uniform",
    "Special work assignment",
    "Urgent protective equipment replacement",
    "Additional allocation",
)


def _add_months(start_date, months):
    month_idx = (start_date.month - 1) + months
    year = start_date.year + (month_idx // 12)
    month = (month_idx % 12) + 1
    day = min(start_date.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def compute_renewal_window(effective_from, renewal_months, as_of_date=None):
    """Compute [period_start, period_end] containing as_of_date anchored at policy effective_from."""
    ref = as_of_date or date.today()
    if isinstance(effective_from, str):
        effective_from = date.fromisoformat(effective_from)
    if ref < effective_from:
        period_start = effective_from
        period_end = _add_months(period_start, renewal_months) - timedelta(days=1)
        return period_start, period_end

    period_start = effective_from
    while True:
        next_start = _add_months(period_start, renewal_months)
        if next_start > ref:
            return period_start, next_start - timedelta(days=1)
        period_start = next_start


def get_or_create_entitlement(employee_id, policy, as_of_date=None, commit=True):
    """Idempotently fetch or create the employee_entitlements row for the current renewal window."""
    period_start, period_end = compute_renewal_window(
        policy["effective_from"],
        int(policy["renewal_period_months"]),
        as_of_date=as_of_date,
    )
    if policy.get("effective_until"):
        eff_until = (
            date.fromisoformat(policy["effective_until"])
            if isinstance(policy["effective_until"], str)
            else policy["effective_until"]
        )
        if eff_until < period_end:
            period_end = eff_until

    db.session.execute(
        text(
            """
            INSERT INTO employee_entitlements (
                employee_id, policy_id, period_start, period_end, allocated_quantity
            )
            VALUES (:eid, :pid, :pstart, :pend, :alloc)
            ON CONFLICT (employee_id, policy_id, period_start) DO NOTHING
            """
        ),
        {
            "eid": int(employee_id),
            "pid": int(policy["id"]),
            "pstart": period_start.isoformat(),
            "pend": period_end.isoformat(),
            "alloc": int(policy["maximum_quantity"]),
        },
    )
    if commit:
        db.session.commit()

    row = db.session.execute(
        text(
            """
            SELECT id, employee_id, policy_id, period_start, period_end, allocated_quantity
            FROM employee_entitlements
            WHERE employee_id = :eid AND policy_id = :pid AND period_start = :pstart
            """
        ),
        {
            "eid": int(employee_id),
            "pid": int(policy["id"]),
            "pstart": period_start.isoformat(),
        },
    ).first()
    return {
        "id": row[0],
        "employee_id": row[1],
        "policy_id": row[2],
        "period_start": str(row[3]),
        "period_end": str(row[4]),
        "allocated_quantity": int(row[5]),
    }


def calculate_entitlement_balance(entitlement_id):
    """Query authoritative PostgreSQL function fn_get_employee_entitlement_balance."""
    row = db.session.execute(
        text(
            """
            SELECT ee.allocated_quantity, bal.issued_quantity, bal.outstanding_quantity,
                   bal.remaining_quantity, ee.period_start, ee.period_end
            FROM employee_entitlements ee
            CROSS JOIN LATERAL public.fn_get_employee_entitlement_balance(ee.id) AS bal
            WHERE ee.id = :id
            """
        ),
        {"id": int(entitlement_id)},
    ).first()
    if not row:
        return None
    return {
        "entitlement_id": int(entitlement_id),
        "allocated_quantity": int(row[0]),
        "issued_quantity": int(row[1]),
        "outstanding_quantity": int(row[2]),
        "remaining_quantity": int(row[3]),
        "period_start": str(row[4]),
        "period_end": str(row[5]),
    }


def get_employee_entitlements_summary(user_id):
    rows = fetch_records(
        """
        SELECT
            ee.id, p.policy_name, c.name AS category_name,
            ee.period_start, ee.period_end, ee.allocated_quantity
        FROM employee_entitlements ee
        JOIN employees e ON e.id = ee.employee_id
        JOIN uniform_policies p ON p.id = ee.policy_id
        JOIN categories c ON c.id = p.category_id
        WHERE e.user_id = :uid
        ORDER BY ee.period_end DESC, c.name ASC
        """,
        {"uid": int(user_id)},
    )
    summary = []
    for r in rows:
        bal = calculate_entitlement_balance(r[0])
        summary.append({
            "entitlement_id": r[0],
            "policy_name": r[1],
            "category_name": r[2],
            "period_start": str(r[3]),
            "period_end": str(r[4]),
            "allocated_quantity": bal["allocated_quantity"],
            "issued_quantity": bal["issued_quantity"],
            "outstanding_quantity": bal["outstanding_quantity"],
            "remaining_quantity": bal["remaining_quantity"],
        })
    return summary


def create_exception_request(user_id, variant_id, requested_quantity, exception_type, reason, original_request_id=None):
    if exception_type not in EXCEPTION_TYPES:
        return False, "Invalid exception type.", None
    reason_clean = (reason or "").strip()
    if not reason_clean:
        return False, "Reason is required for exception requests.", None
    try:
        vid = int(variant_id)
        qty = int(requested_quantity)
    except (TypeError, ValueError):
        return False, "Invalid variant or quantity.", None
    if qty < 1:
        return False, "Requested quantity must be at least 1.", None

    emp = fetch_records("SELECT id, employment_status FROM employees WHERE user_id = :uid", {"uid": int(user_id)})
    if not emp or emp[0][1] != "Active":
        return False, "Active employee profile is required.", None
    emp_id = emp[0][0]

    if not fetch_records("SELECT id FROM uniform_variants WHERE id = :vid AND active = TRUE", {"vid": vid}):
        return False, "Selected variant is not active.", None

    orig_id = None
    if original_request_id not in (None, ""):
        try:
            orig_id = int(original_request_id)
        except (TypeError, ValueError):
            return False, "Invalid original request ID.", None

    try:
        exc_id = db.session.execute(
            text(
                """
                INSERT INTO uniform_exception_requests (
                    employee_id, original_request_id, variant_id, requested_quantity,
                    exception_type, reason, status
                )
                VALUES (:eid, :orig, :vid, :qty, :etype, :reason, 'Pending')
                RETURNING id
                """
            ),
            {
                "eid": emp_id,
                "orig": orig_id,
                "vid": vid,
                "qty": qty,
                "etype": exception_type,
                "reason": reason_clean,
            },
        ).scalar()
        db.session.commit()
        return True, "Exception request submitted for administrator review.", exc_id
    except Exception:
        db.session.rollback()
        raise


def get_exception_requests(user_id=None):
    sql = """
        SELECT
            ex.id, e.employee_code, e.full_name,
            p.product_name, so.size_label, v.sku,
            ex.requested_quantity, ex.exception_type, ex.reason,
            ex.status, ex.review_notes, ex.created_at, ex.reviewed_at
        FROM uniform_exception_requests ex
        JOIN employees e ON e.id = ex.employee_id
        JOIN uniform_variants v ON v.id = ex.variant_id
        JOIN uniform_products p ON p.id = v.product_id
        JOIN size_options so ON so.id = v.size_option_id
        WHERE 1=1
    """
    params = {}
    if user_id is not None:
        sql += " AND e.user_id = :uid"
        params["uid"] = int(user_id)
    sql += " ORDER BY ex.created_at DESC, ex.id DESC"
    rows = fetch_records(sql, params)
    return [
        {
            "id": r[0],
            "employee_code": r[1],
            "employee_name": r[2],
            "product_name": r[3],
            "size_label": r[4],
            "sku": r[5],
            "requested_quantity": int(r[6]),
            "exception_type": r[7],
            "reason": r[8],
            "status": r[9],
            "review_notes": r[10] or "",
            "created_at": r[11].strftime("%Y-%m-%d %H:%M") if r[11] else "",
            "reviewed_at": r[12].strftime("%Y-%m-%d %H:%M") if r[12] else "—",
        }
        for r in rows
    ]
