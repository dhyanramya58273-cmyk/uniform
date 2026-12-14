import secrets
from sqlalchemy import text
from models import db, fetch_records


RETURN_REASONS = (
    "Damaged uniform",
    "Incorrect size",
    "Incorrect product",
    "Manufacturing defect",
    "End of employment",
    "Other",
)

RETURN_CONDITIONS = (
    "Reusable",
    "Requires inspection or cleaning",
    "Damaged",
    "Disposal required",
)


def get_return_exchange_policy():
    rows = fetch_records(
        "SELECT id, policy_name, allow_entitlement_credit_on_return, allow_cross_product_exchange FROM return_exchange_policies WHERE is_active = TRUE ORDER BY id LIMIT 1"
    )
    if not rows:
        return {"id": None, "policy_name": "Default", "allow_entitlement_credit_on_return": False, "allow_cross_product_exchange": False}
    r = rows[0]
    return {
        "id": r[0],
        "policy_name": r[1],
        "allow_entitlement_credit_on_return": bool(r[2]),
        "allow_cross_product_exchange": bool(r[3]),
    }


def update_return_exchange_policy(allow_credit, allow_cross_product, actor_id):
    db.session.execute(
        text(
            """
            UPDATE return_exchange_policies
            SET allow_entitlement_credit_on_return = :ac,
                allow_cross_product_exchange = :acp,
                updated_by = :uid,
                updated_at = CURRENT_TIMESTAMP
            WHERE is_active = TRUE
            """
        ),
        {"ac": bool(allow_credit), "acp": bool(allow_cross_product), "uid": int(actor_id) if actor_id else None},
    )
    db.session.commit()
    return True, "Return & exchange policy updated."


def get_employee_issued_uniforms(user_id):
    rows = fetch_records(
        """
        SELECT
            ur.id AS request_id,
            ur.variant_id,
            COALESCE(ur.quantity_requested, 1) AS issued_qty,
            COALESCE(ur.requested_product_name, p.product_name, u.uniform_name) AS product_name,
            COALESCE(ur.requested_sku, v.sku, '') AS sku,
            COALESCE(ur.requested_size_label, so.size_label, u.size, '') AS size_label,
            ur.issued_date,
            dr.id AS receipt_id,
            dr.receipt_reference,
            COALESCE((
                SELECT SUM(ret.returned_quantity)
                FROM uniform_returns ret
                WHERE ret.request_id = ur.id AND ret.return_status <> 'Rejected'
            ), 0) AS already_returned
        FROM uniform_requests ur
        LEFT JOIN uniform_variants v ON v.id = ur.variant_id
        LEFT JOIN uniform_products p ON p.id = v.product_id
        LEFT JOIN size_options so ON so.id = v.size_option_id
        LEFT JOIN uniforms u ON u.id = ur.uniform_id
        LEFT JOIN distribution_receipts dr ON dr.request_id = ur.id
        WHERE ur.user_id = :uid
          AND ur.status IN ('Issued', 'Completed')
          AND ur.variant_id IS NOT NULL
        ORDER BY ur.id DESC
        """,
        {"uid": int(user_id)},
    )
    return [
        {
            "request_id": r[0], "variant_id": r[1], "issued_qty": int(r[2]),
            "product_name": r[3], "sku": r[4], "size_label": r[5],
            "issued_date": r[6].isoformat() if r[6] else "",
            "receipt_id": r[7], "receipt_reference": r[8] or "Legacy",
            "already_returned": int(r[9]), "returnable_qty": max(int(r[2]) - int(r[9]), 0),
        }
        for r in rows
    ]


def submit_return_request(user_id, request_id, returned_qty, reason, idempotency_key=None):
    try:
        req_id = int(request_id)
        qty = int(returned_qty)
    except (TypeError, ValueError):
        return False, "Invalid request or return quantity.", None

    if qty <= 0:
        return False, "Return quantity must be positive.", None
    if reason not in RETURN_REASONS:
        return False, "Please select a valid return reason.", None

    ikey = (idempotency_key or "").strip() or None
    if ikey and fetch_records("SELECT id FROM uniform_returns WHERE idempotency_key = :k", {"k": ikey}):
        return False, "Duplicate return submission prevented.", None

    try:
        req = db.session.execute(
            text(
                """
                SELECT ur.id, ur.user_id, ur.variant_id, COALESCE(ur.quantity_requested, 1) AS qty_issued,
                       ur.status, e.id AS employee_id, dr.id AS receipt_id
                FROM uniform_requests ur
                JOIN employees e ON e.user_id = ur.user_id
                LEFT JOIN distribution_receipts dr ON dr.request_id = ur.id
                WHERE ur.id = :rid
                FOR UPDATE OF ur
                """
            ),
            {"rid": req_id},
        ).mappings().first()

        if not req:
            db.session.rollback()
            return False, "Original issuance record not found.", None
        if int(req["user_id"]) != int(user_id):
            db.session.rollback()
            return False, "You cannot submit a return for another employee's issuance.", None
        if req["status"] not in ("Issued", "Completed"):
            db.session.rollback()
            return False, "Only issued uniforms can be returned.", None

        already_ret = db.session.execute(
            text(
                "SELECT COALESCE(SUM(returned_quantity), 0) FROM uniform_returns WHERE request_id = :rid AND return_status <> 'Rejected'"
            ),
            {"rid": req_id},
        ).scalar()
        if (int(already_ret) + qty) > int(req["qty_issued"]):
            db.session.rollback()
            return False, f"Return quantity exceeds remaining returnable units ({int(req['qty_issued']) - int(already_ret)}).", None

        ref = f"RET-{secrets.token_hex(4).upper()}"
        ret_id = db.session.execute(
            text(
                """
                INSERT INTO uniform_returns (
                    return_reference, distribution_receipt_id, request_id, employee_id,
                    original_variant_id, returned_quantity, reason, return_status, idempotency_key
                )
                VALUES (:ref, :drid, :rid, :eid, :vid, :qty, :reason, 'Requested', :ikey)
                RETURNING id
                """
            ),
            {
                "ref": ref, "drid": req["receipt_id"], "rid": req_id,
                "eid": req["employee_id"], "vid": req["variant_id"],
                "qty": qty, "reason": reason, "ikey": ikey,
            },
        ).scalar()
        db.session.commit()
        return True, f"Return request {ref} submitted.", ret_id
    except Exception as exc:
        db.session.rollback()
        return False, str(getattr(exc, "orig", exc)).splitlines()[0], None


def review_return_request(return_id, new_status, actor_id):
    if new_status not in ("Approved", "Rejected", "Awaiting Collection", "Received"):
        return False, "Invalid return review status."
    try:
        ret = db.session.execute(
            text("SELECT id, return_status FROM uniform_returns WHERE id = :id FOR UPDATE"),
            {"id": int(return_id)},
        ).mappings().first()
        if not ret:
            db.session.rollback()
            return False, "Return request not found."
        if ret["return_status"] in ("Completed", "Rejected"):
            db.session.rollback()
            return False, f"Return is already {ret['return_status']}."

        db.session.execute(
            text(
                """
                UPDATE uniform_returns
                SET return_status = :st,
                    reviewed_by = :uid,
                    received_date = CASE WHEN :is_rec THEN CURRENT_DATE ELSE received_date END,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = :id
                """
            ),
            {"st": new_status, "is_rec": new_status == "Received", "uid": int(actor_id) if actor_id else None, "id": int(return_id)},
        )
        db.session.commit()
        return True, f"Return updated to {new_status}."
    except Exception as exc:
        db.session.rollback()
        return False, str(getattr(exc, "orig", exc)).splitlines()[0]


def inspect_and_complete_return(return_id, condition, inspection_result, actor_id):
    try:
        db.session.execute(
            text("CALL public.sp_complete_return_inspection(:rid, :cond, :res, :act)"),
            {
                "rid": int(return_id),
                "cond": condition,
                "res": (inspection_result or "").strip() or None,
                "act": int(actor_id) if actor_id else None,
            },
        )
        policy = get_return_exchange_policy()
        if condition == "Reusable" and policy["allow_entitlement_credit_on_return"]:
            ret = db.session.execute(
                text(
                    """
                    SELECT r.id, r.request_id, r.returned_quantity, ur.entitlement_id
                    FROM uniform_returns r
                    JOIN uniform_requests ur ON ur.id = r.request_id
                    WHERE r.id = :rid
                    """
                ),
                {"rid": int(return_id)},
            ).mappings().first()
            if ret and ret["entitlement_id"]:
                db.session.execute(
                    text(
                        """
                        INSERT INTO entitlement_transactions (
                            entitlement_id, request_id, quantity, transaction_type, performed_by, idempotency_key
                        )
                        VALUES (:eid, :req_id, :qty, 'ADJUSTMENT', :uid, :ikey)
                        ON CONFLICT (idempotency_key) DO NOTHING
                        """
                    ),
                    {
                        "eid": ret["entitlement_id"],
                        "req_id": ret["request_id"],
                        "qty": -int(ret["returned_quantity"]),
                        "uid": int(actor_id) if actor_id else None,
                        "ikey": f"RET-CREDIT-{return_id}",
                    },
                )
                db.session.execute(
                    text("UPDATE uniform_returns SET entitlement_credited = TRUE WHERE id = :rid"),
                    {"rid": int(return_id)},
                )
        db.session.commit()
        return True, f"Return inspection completed ({condition})."
    except Exception as exc:
        db.session.rollback()
        return False, str(getattr(exc, "orig", exc)).splitlines()[0]


def dispose_or_release_quarantine(quarantine_id, action, qty, notes, actor_id):
    try:
        db.session.execute(
            text("CALL public.sp_quarantine_disposition(:qid, :act, :qty, :notes, :uid)"),
            {
                "qid": int(quarantine_id),
                "act": action,
                "qty": int(qty),
                "notes": (notes or "").strip() or None,
                "uid": int(actor_id) if actor_id else None,
            },
        )
        db.session.commit()
        return True, f"Quarantine {action.lower()} completed."
    except Exception as exc:
        db.session.rollback()
        return False, str(getattr(exc, "orig", exc)).splitlines()[0]


def submit_exchange_request(user_id, return_id, replacement_variant_id, qty, reason="", idempotency_key=None):
    try:
        ret_id = int(return_id)
        rep_vid = int(replacement_variant_id)
        ex_qty = int(qty)
    except (TypeError, ValueError):
        return False, "Invalid return or replacement variant.", None

    if ex_qty <= 0:
        return False, "Exchange quantity must be positive.", None

    ikey = (idempotency_key or "").strip() or None
    if ikey and fetch_records("SELECT id FROM uniform_exchanges WHERE idempotency_key = :k", {"k": ikey}):
        return False, "Duplicate exchange request prevented.", None

    policy = get_return_exchange_policy()
    try:
        ret = db.session.execute(
            text(
                """
                SELECT r.id, r.request_id, r.employee_id, r.original_variant_id, r.returned_quantity,
                       r.return_status, e.user_id, v.product_id AS orig_product_id
                FROM uniform_returns r
                JOIN employees e ON e.id = r.employee_id
                JOIN uniform_variants v ON v.id = r.original_variant_id
                WHERE r.id = :rid
                FOR UPDATE OF r
                """
            ),
            {"rid": ret_id},
        ).mappings().first()

        if not ret:
            db.session.rollback()
            return False, "Return record not found.", None
        if int(ret["user_id"]) != int(user_id):
            db.session.rollback()
            return False, "You cannot request an exchange for another employee's return.", None
        if ret["return_status"] == "Rejected":
            db.session.rollback()
            return False, "Cannot exchange a rejected return.", None
        if ex_qty > int(ret["returned_quantity"]):
            db.session.rollback()
            return False, "Exchange quantity cannot exceed returned quantity.", None

        rep_var = fetch_records(
            "SELECT id, product_id, active FROM uniform_variants WHERE id = :vid",
            {"vid": rep_vid},
        )
        if not rep_var or not bool(rep_var[0][2]):
            db.session.rollback()
            return False, "Selected replacement variant is unavailable or inactive.", None
        if not policy["allow_cross_product_exchange"] and int(rep_var[0][1]) != int(ret["orig_product_id"]):
            db.session.rollback()
            return False, "Replacement must be a valid size/variant of the same uniform product.", None

        ex_ref = f"EXC-{secrets.token_hex(4).upper()}"
        ex_id = db.session.execute(
            text(
                """
                INSERT INTO uniform_exchanges (
                    exchange_reference, original_request_id, employee_id, return_id,
                    original_variant_id, replacement_variant_id, exchange_quantity,
                    exchange_reason, approval_status, issuance_status, idempotency_key
                )
                VALUES (:ref, :req, :eid, :ret, :ovid, :rvid, :qty, :reason, 'Pending', 'Pending', :ikey)
                RETURNING id
                """
            ),
            {
                "ref": ex_ref, "req": ret["request_id"], "eid": ret["employee_id"],
                "ret": ret_id, "ovid": ret["original_variant_id"], "rvid": rep_vid,
                "qty": ex_qty, "reason": (reason or "").strip() or None, "ikey": ikey,
            },
        ).scalar()
        db.session.commit()
        return True, f"Exchange request {ex_ref} submitted.", ex_id
    except Exception as exc:
        db.session.rollback()
        return False, str(getattr(exc, "orig", exc)).splitlines()[0], None


def approve_exchange_request(exchange_id, actor_id):
    try:
        db.session.execute(
            text("CALL public.sp_approve_exchange(:eid, :act)"),
            {"eid": int(exchange_id), "act": int(actor_id) if actor_id else None},
        )
        db.session.commit()
        st = fetch_records("SELECT approval_status FROM uniform_exchanges WHERE id = :id", {"id": int(exchange_id)})[0][0]
        if st == "Awaiting Stock":
            return True, "Exchange placed in Awaiting Stock (insufficient replacement inventory)."
        return True, "Exchange approved and replacement stock reserved."
    except Exception as exc:
        db.session.rollback()
        return False, str(getattr(exc, "orig", exc)).splitlines()[0]


def issue_exchange_request(exchange_id, actor_id):
    try:
        db.session.execute(
            text("CALL public.sp_issue_exchange(:eid, :act)"),
            {"eid": int(exchange_id), "act": int(actor_id) if actor_id else None},
        )
        db.session.commit()
        return True, "Replacement uniform issued for exchange (no extra entitlement consumed)."
    except Exception as exc:
        db.session.rollback()
        return False, str(getattr(exc, "orig", exc)).splitlines()[0]


def list_returns(user_id=None):
    where = "WHERE e.user_id = :uid" if user_id is not None else ""
    params = {"uid": int(user_id)} if user_id is not None else {}
    rows = fetch_records(
        f"""
        SELECT r.id, r.return_reference, r.request_id, COALESCE(e.full_name, u.name),
               COALESCE(e.employee_code, u.employee_id), v.sku, p.product_name, so.size_label,
               r.returned_quantity, r.reason, r.physical_condition, r.return_status, r.created_at
        FROM uniform_returns r
        JOIN employees e ON e.id = r.employee_id
        JOIN users u ON u.id = e.user_id
        JOIN uniform_variants v ON v.id = r.original_variant_id
        JOIN uniform_products p ON p.id = v.product_id
        JOIN size_options so ON so.id = v.size_option_id
        {where}
        ORDER BY r.id DESC
        """,
        params,
    )
    return [
        {
            "id": r[0], "return_reference": r[1], "request_id": r[2],
            "employee_name": r[3], "employee_code": r[4], "sku": r[5],
            "product_name": r[6], "size_label": r[7], "returned_quantity": int(r[8]),
            "reason": r[9], "physical_condition": r[10] or "—", "return_status": r[11],
            "created_at": r[12].strftime("%Y-%m-%d %H:%M") if r[12] else "",
        }
        for r in rows
    ]


def list_quarantined_inventory():
    rows = fetch_records(
        """
        SELECT q.id, v.sku, p.product_name, so.size_label, r.return_reference,
               q.quantity, q.remaining_quantity, q.quarantine_status, q.notes
        FROM inventory_quarantine q
        JOIN uniform_variants v ON v.id = q.uniform_variant_id
        JOIN uniform_products p ON p.id = v.product_id
        JOIN size_options so ON so.id = v.size_option_id
        JOIN uniform_returns r ON r.id = q.return_id
        ORDER BY q.id DESC
        """
    )
    return [
        {
            "id": r[0], "sku": r[1], "product_name": r[2], "size_label": r[3],
            "return_reference": r[4], "quantity": int(r[5]),
            "remaining_quantity": int(r[6]), "quarantine_status": r[7], "notes": r[8] or "",
        }
        for r in rows
    ]


def list_exchanges(user_id=None):
    where = "WHERE e.user_id = :uid" if user_id is not None else ""
    params = {"uid": int(user_id)} if user_id is not None else {}
    rows = fetch_records(
        f"""
        SELECT ex.id, ex.exchange_reference, r.return_reference, COALESCE(e.full_name, u.name),
               ov.sku AS orig_sku, rv.sku AS rep_sku, p.product_name, rso.size_label AS rep_size,
               ex.exchange_quantity, ex.approval_status, ex.issuance_status, ex.created_at
        FROM uniform_exchanges ex
        JOIN uniform_returns r ON r.id = ex.return_id
        JOIN employees e ON e.id = ex.employee_id
        JOIN users u ON u.id = e.user_id
        JOIN uniform_variants ov ON ov.id = ex.original_variant_id
        JOIN uniform_variants rv ON rv.id = ex.replacement_variant_id
        JOIN uniform_products p ON p.id = rv.product_id
        JOIN size_options rso ON rso.id = rv.size_option_id
        {where}
        ORDER BY ex.id DESC
        """,
        params,
    )
    return [
        {
            "id": r[0], "exchange_reference": r[1], "return_reference": r[2],
            "employee_name": r[3], "orig_sku": r[4], "rep_sku": r[5],
            "product_name": r[6], "rep_size": r[7], "exchange_quantity": int(r[8]),
            "approval_status": r[9], "issuance_status": r[10],
            "created_at": r[11].strftime("%Y-%m-%d %H:%M") if r[11] else "",
        }
        for r in rows
    ]
