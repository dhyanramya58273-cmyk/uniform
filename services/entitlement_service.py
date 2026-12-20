from datetime import date
from sqlalchemy import text
from models import db
from models.eligibility_model import resolve_employee_eligibility
from models.entitlement_model import (
    calculate_entitlement_balance,
    get_or_create_entitlement,
)


def review_exception_request(exc_id, decision, review_notes, admin_user_id):
    """Administrator-only review of an exception request; approval explicitly grants additional entitlement."""
    if decision not in ("Approved", "Rejected"):
        return False, "Decision must be Approved or Rejected."
    notes_clean = (review_notes or "").strip()
    if decision == "Rejected" and not notes_clean:
        return False, "Review notes are required when rejecting an exception."

    try:
        row = db.session.execute(
            text(
                """
                SELECT ex.id, ex.employee_id, ex.variant_id, ex.requested_quantity, ex.status,
                       e.user_id, p.id AS product_id, p.category_id
                FROM uniform_exception_requests ex
                JOIN employees e ON e.id = ex.employee_id
                JOIN uniform_variants v ON v.id = ex.variant_id
                JOIN uniform_products p ON p.id = v.product_id
                WHERE ex.id = :id
                FOR UPDATE OF ex
                """
            ),
            {"id": int(exc_id)},
        ).first()
        if not row:
            db.session.rollback()
            return False, "Exception request not found."
        if row[4] != "Pending":
            db.session.rollback()
            return False, "Exception request has already been reviewed."

        emp_id, req_qty, user_id, prod_id, cat_id = row[1], int(row[3]), row[5], row[6], row[7]

        if decision == "Approved":
            elig = resolve_employee_eligibility(user_id, prod_id, cat_id)
            if not elig["eligible"]:
                db.session.rollback()
                return False, f"Cannot approve exception: {elig['reason']}"

            entitlement = get_or_create_entitlement(emp_id, elig["policy"], commit=False)
            db.session.execute(
                text(
                    "UPDATE employee_entitlements "
                    "SET allocated_quantity = allocated_quantity + :qty, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = :eid"
                ),
                {"qty": req_qty, "eid": entitlement["id"]},
            )
            db.session.execute(
                text(
                    """
                    INSERT INTO entitlement_transactions (
                        entitlement_id, request_id, quantity, transaction_type, performed_by, idempotency_key
                    )
                    VALUES (:ent_id, NULL, :qty, 'EXCEPTION_GRANT', :admin_id, :ikey)
                    """
                ),
                {
                    "ent_id": entitlement["id"],
                    "qty": req_qty,
                    "admin_id": admin_user_id,
                    "ikey": f"EXC-{int(exc_id)}",
                },
            )

        db.session.execute(
            text(
                """
                UPDATE uniform_exception_requests
                SET status = :st, reviewed_by = :admin_id, review_notes = :notes, reviewed_at = CURRENT_TIMESTAMP
                WHERE id = :id
                """
            ),
            {"st": decision, "admin_id": admin_user_id, "notes": notes_clean or decision, "id": int(exc_id)},
        )
        db.session.commit()
        return True, f"Exception request {decision.lower()}."
    except Exception:
        db.session.rollback()
        raise


def get_catalog_eligibility_context(user_id, product_id, category_id, as_of_date=None):
    """Compute eligibility and remaining allowance for staff catalog & wizard views."""
    elig = resolve_employee_eligibility(user_id, product_id, category_id, as_of_date=as_of_date)
    if not elig["eligible"]:
        return {
            "eligible": False,
            "reason": elig["reason"],
            "policy": None,
            "balance": None,
        }

    entitlement = get_or_create_entitlement(elig["employee_id"], elig["policy"], as_of_date=as_of_date, commit=True)
    balance = calculate_entitlement_balance(entitlement["id"])
    return {
        "eligible": True,
        "reason": "Eligible",
        "policy": elig["policy"],
        "balance": balance,
    }


def get_catalog_eligibility_contexts(user_id, products, as_of_date=None):
    """Batch get_catalog_eligibility_context for a catalog page (removes the per-product N+1).
    Entitlement provisioning and balances are unchanged; they are computed once per policy,
    since every product under the same policy shares that entitlement."""
    from models.eligibility_model import resolve_employee_eligibility_batch

    eligs = resolve_employee_eligibility_batch(
        user_id, [(p["product_id"], p["category_id"]) for p in products], as_of_date=as_of_date
    )
    by_policy = {}
    result = {}
    for p in products:
        key = (int(p["product_id"]), int(p["category_id"]))
        elig = eligs[key]
        if not elig["eligible"]:
            result[key] = {"eligible": False, "reason": elig["reason"], "policy": None, "balance": None}
            continue
        pol_key = (elig["employee_id"], elig["policy"]["id"])
        if pol_key not in by_policy:
            entitlement = get_or_create_entitlement(elig["employee_id"], elig["policy"], as_of_date=as_of_date, commit=True)
            by_policy[pol_key] = calculate_entitlement_balance(entitlement["id"])
        result[key] = {"eligible": True, "reason": "Eligible", "policy": elig["policy"], "balance": by_policy[pol_key]}
    return result
