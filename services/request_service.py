import os
from datetime import date
from sqlalchemy import text
from models import db, fetch_records
from models.eligibility_model import resolve_employee_eligibility
from models.entitlement_model import calculate_entitlement_balance, get_or_create_entitlement


ALLOWED_TRANSITIONS = {
    "Pending": {"Under Review", "Approved", "Rejected", "Cancelled"},
    "Under Review": {"Approved", "Rejected"},
    "Approved": {"Issued", "Rejected", "Cancelled", "Expired"},
    "Issued": {"Completed"},
    "Completed": set(),
    "Rejected": set(),
    "Cancelled": set(),
    "Expired": set(),
}


def submit_eligible_request(
    user_id,
    variant_id_raw,
    quantity_raw,
    request_reason,
    idempotency_key=None,
    as_of_date=None,
):
    """
    Atomically validate eligibility, lock employee_entitlements FOR UPDATE, verify stock & remaining
    allowance, and insert uniform_requests + request_status_history.
    """
    reason = (request_reason or "").strip()
    if not reason:
        return False, "Request reason is required.", None

    try:
        vid = int(variant_id_raw)
    except (TypeError, ValueError):
        return False, "Please select a valid uniform variant.", None

    try:
        qty_req = int(quantity_raw)
    except (TypeError, ValueError):
        return False, "Requested quantity must be a whole number.", None
    if qty_req < 1:
        return False, "Requested quantity must be at least 1.", None

    ikey = (idempotency_key or "").strip() or None
    if ikey:
        existing_idem = fetch_records(
            "SELECT id FROM uniform_requests WHERE idempotency_key = :ikey",
            {"ikey": ikey},
        )
        if existing_idem:
            return True, "Request already submitted.", existing_idem[0][0]

    var_row = fetch_records(
        """
        SELECT
            v.id, v.active, p.id, p.active, p.category_id, c.active,
            p.product_name, so.size_label, v.sku, v.legacy_uniform_id,
            inv.on_hand_quantity, inv.reserved_quantity
        FROM uniform_variants v
        JOIN uniform_products p ON p.id = v.product_id
        JOIN categories c ON c.id = p.category_id
        JOIN size_options so ON so.id = v.size_option_id
        JOIN inventory inv ON inv.variant_id = v.id
        WHERE v.id = :vid
        """,
        {"vid": vid},
    )
    if not var_row:
        return False, "Selected uniform variant was not found.", None

    r = var_row[0]
    if not (bool(r[1]) and bool(r[3]) and bool(r[5])):
        return False, "Selected uniform variant is currently inactive.", None

    prod_id, cat_id = int(r[2]), int(r[4])
    avail_stock = int(r[10]) - int(r[11])
    if avail_stock <= 0:
        return False, "Selected uniform variant is out of stock.", None
    if qty_req > avail_stock:
        return False, f"Requested quantity ({qty_req}) exceeds available stock ({avail_stock}).", None

    elig = resolve_employee_eligibility(user_id, prod_id, cat_id, as_of_date=as_of_date)
    if not elig["eligible"]:
        return False, elig["reason"], None

    try:
        # Ensure entitlement row exists, then lock it FOR UPDATE to prevent concurrent over-allocation
        entitlement = get_or_create_entitlement(elig["employee_id"], elig["policy"], as_of_date=as_of_date, commit=False)
        db.session.execute(
            text("SELECT id FROM employee_entitlements WHERE id = :eid FOR UPDATE"),
            {"eid": entitlement["id"]},
        )

        dup_active = db.session.execute(
            text(
                """
                SELECT id FROM uniform_requests
                WHERE user_id = :uid AND variant_id = :vid
                  AND status IN ('Pending', 'Under Review', 'Approved')
                LIMIT 1
                """
            ),
            {"uid": int(user_id), "vid": vid},
        ).first()
        if dup_active:
            db.session.rollback()
            return False, "You already have an active request for this uniform variant.", None

        bal = calculate_entitlement_balance(entitlement["id"])
        if qty_req > bal["remaining_quantity"]:
            db.session.rollback()
            return (
                False,
                f"Requested quantity ({qty_req}) exceeds remaining allowance ({bal['remaining_quantity']}).",
                None,
            )

        req_id = db.session.execute(
            text(
                """
                INSERT INTO uniform_requests (
                    user_id, uniform_id, variant_id, quantity_requested,
                    requested_product_name, requested_size_label, requested_sku,
                    entitlement_id, policy_id, idempotency_key,
                    request_date, request_reason, status
                )
                VALUES (
                    :uid, :luid, :vid, :qty,
                    :pname, :slabel, :sku,
                    :ent_id, :pol_id, :ikey,
                    :rdate, :reason, 'Pending'
                )
                RETURNING id
                """
            ),
            {
                "uid": int(user_id),
                "luid": r[9],
                "vid": vid,
                "qty": qty_req,
                "pname": r[6],
                "slabel": r[7],
                "sku": r[8],
                "ent_id": entitlement["id"],
                "pol_id": elig["policy"]["id"],
                "ikey": ikey,
                "rdate": (as_of_date or date.today()).isoformat(),
                "reason": reason,
            },
        ).scalar()

        db.session.commit()
        return True, "Uniform request submitted successfully.", req_id
    except Exception:
        db.session.rollback()
        raise


def transition_request_status(request_id, target_status, actor_user_id, actor_role, remarks=""):
    """Single authoritative request state machine transition with history logging."""
    req_id = int(request_id)
    remarks_clean = (remarks or "").strip()

    if target_status == "Rejected" and not remarks_clean:
        return False, "A rejection reason is required."

    try:
        row = db.session.execute(
            text(
                """
                SELECT ur.id, ur.user_id, ur.status, ur.entitlement_id, ur.policy_id,
                       COALESCE(ur.quantity_requested, 1), v.product_id, p.category_id
                FROM uniform_requests ur
                LEFT JOIN uniform_variants v ON v.id = ur.variant_id
                LEFT JOIN uniform_products p ON p.id = v.product_id
                WHERE ur.id = :id
                FOR UPDATE OF ur
                """
            ),
            {"id": req_id},
        ).first()
        if not row:
            db.session.rollback()
            return False, "Uniform request not found."

        owner_uid, current_status, ent_id, pol_id, qty_req, prod_id, cat_id = (
            row[1], row[2], row[3], row[4], int(row[5]), row[6], row[7]
        )

        if target_status == "Cancelled":
            if int(owner_uid) != int(actor_user_id) and actor_role not in ("Store Supervisor", "Administrator"):
                db.session.rollback()
                return False, "You can only cancel your own requests."
            if current_status not in ("Pending", "Approved"):
                db.session.rollback()
                return False, "Only Pending or Approved requests can be cancelled."
        else:
            if actor_role != "Store Supervisor":
                db.session.rollback()
                return False, "Only a Store Supervisor can perform this transition."

        if target_status not in ALLOWED_TRANSITIONS.get(current_status, set()):
            db.session.rollback()
            return False, f"Invalid transition from '{current_status}' to '{target_status}'."

        # Phase 5: Approval atomically reserves stock via sp_approve_and_reserve_request
        if target_status == "Approved":
            expiry_days = int(os.getenv("RESERVATION_EXPIRY_DAYS", "7"))
            try:
                db.session.execute(
                    text("CALL public.sp_approve_and_reserve_request(:rid, :sup_id, :exp)"),
                    {
                        "rid": req_id,
                        "sup_id": int(actor_user_id) if actor_user_id is not None else None,
                        "exp": expiry_days,
                    },
                )
                db.session.commit()
                return True, "Request approved and stock reserved."
            except Exception as exc:
                db.session.rollback()
                msg = str(getattr(exc, "orig", exc)).splitlines()[0]
                return False, msg

        # Phase 5: Cancelling or rejecting an Approved request releases its active reservation atomically
        if current_status == "Approved" and target_status in ("Cancelled", "Rejected"):
            active_res = db.session.execute(
                text(
                    "SELECT id FROM stock_reservations "
                    "WHERE request_id = :rid AND reservation_status = 'Active' LIMIT 1"
                ),
                {"rid": req_id},
            ).first()
            if active_res:
                try:
                    db.session.execute(
                        text("CALL public.sp_release_stock_reservation(:res_id, :uid, :reason, :req_st)"),
                        {
                            "res_id": int(active_res[0]),
                            "uid": int(actor_user_id) if actor_user_id is not None else None,
                            "reason": remarks_clean or f"Request {target_status.lower()}",
                            "req_st": target_status,
                        },
                    )
                    db.session.commit()
                    return True, f"Request {target_status.lower()} and stock reservation released."
                except Exception as exc:
                    db.session.rollback()
                    msg = str(getattr(exc, "orig", exc)).splitlines()[0]
                    return False, msg

        if actor_user_id is not None:
            db.session.execute(
                text("SELECT set_config('app.actor_user_id', :uid, TRUE)"),
                {"uid": str(int(actor_user_id))},
            )
        db.session.execute(
            text("SELECT set_config('app.change_reason', :rem, TRUE)"),
            {"rem": remarks_clean or f"Status changed to {target_status}"},
        )

        rej_val = remarks_clean if target_status == "Rejected" else None
        res = db.session.execute(
            text(
                """
                UPDATE uniform_requests
                SET status = :target,
                    rejection_reason = COALESCE(:rej_reason, rejection_reason),
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = :id AND status = :current
                """
            ),
            {"target": target_status, "rej_reason": rej_val, "id": req_id, "current": current_status},
        )
        if res.rowcount != 1:
            db.session.rollback()
            return False, "Request was modified concurrently."

        db.session.commit()
        return True, f"Request updated to {target_status}."
    except Exception:
        db.session.rollback()
        raise


def issue_approved_request(request_id, supervisor_user_id, simulate_failure=False):
    """Authoritative issuance via PostgreSQL stored procedure sp_issue_uniform_request."""
    req_id = int(request_id)
    try:
        db.session.execute(
            text("CALL public.sp_issue_uniform_request(:rid, :sup_id)"),
            {"rid": req_id, "sup_id": int(supervisor_user_id) if supervisor_user_id is not None else None},
        )
        if simulate_failure:
            raise RuntimeError("Simulated mid-transaction failure")
        db.session.commit()
        return True, "Uniform issued successfully."
    except RuntimeError:
        db.session.rollback()
        raise
    except Exception as exc:
        db.session.rollback()
        msg = str(getattr(exc, "orig", exc)).splitlines()[0]
        return False, msg


def get_request_timeline(request_id, viewer_user_id=None, viewer_role=None):
    rows = fetch_records(
        """
        SELECT
            ur.id, ur.user_id,
            COALESCE(ur.requested_product_name, p.product_name, u.uniform_name) AS product_name,
            COALESCE(ur.requested_size_label, so.size_label, u.size, '') AS size_label,
            COALESCE(ur.requested_sku, v.sku, '') AS sku,
            COALESCE(ur.quantity_requested, 1) AS qty,
            ur.status, ur.request_date, ur.issued_date, ur.rejection_reason,
            s.name AS employee_name, e.employee_code
        FROM uniform_requests ur
        JOIN users s ON s.id = ur.user_id
        LEFT JOIN employees e ON e.user_id = ur.user_id
        LEFT JOIN uniform_variants v ON v.id = ur.variant_id
        LEFT JOIN uniform_products p ON p.id = v.product_id
        LEFT JOIN size_options so ON so.id = v.size_option_id
        LEFT JOIN uniforms u ON u.id = ur.uniform_id
        WHERE ur.id = :id
        """,
        {"id": int(request_id)},
    )
    if not rows:
        return None
    r = rows[0]
    if viewer_role in ("Staff Member", "Employee") and int(r[1]) != int(viewer_user_id):
        return "forbidden"

    events = fetch_records(
        """
        SELECT h.previous_status, h.new_status, h.remarks, h.changed_at, COALESCE(u.name, 'System')
        FROM request_status_history h
        LEFT JOIN users u ON u.id = h.changed_by
        WHERE h.request_id = :id
        ORDER BY h.changed_at ASC, h.id ASC
        """,
        {"id": int(request_id)},
    )
    return {
        "id": r[0],
        "request_id": f"REQ-{r[0]:03d}",
        "product_name": r[2],
        "size_label": r[3],
        "sku": r[4],
        "quantity_requested": int(r[5]),
        "status": r[6],
        "request_date": str(r[7]),
        "issued_date": str(r[8]) if r[8] else "—",
        "rejection_reason": r[9] or "",
        "employee_name": r[10],
        "employee_code": r[11] or "—",
        "events": [
            {
                "previous_status": ev[0],
                "new_status": ev[1],
                "remarks": ev[2] or "",
                "changed_at": ev[3].strftime("%Y-%m-%d %H:%M") if ev[3] else "",
                "changed_by": ev[4],
            }
            for ev in events
        ],
    }
