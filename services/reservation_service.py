import os
from datetime import datetime, timezone
from sqlalchemy import text
from models import db, fetch_records


DEFAULT_EXPIRY_DAYS = int(os.getenv("RESERVATION_EXPIRY_DAYS", "7"))


def get_reservations_list(filter_mode="all"):
    where = "WHERE 1=1"
    if filter_mode == "active":
        where += " AND sr.reservation_status = 'Active'"
    elif filter_mode == "expiring_soon":
        where += " AND sr.reservation_status = 'Active' AND sr.expires_at IS NOT NULL AND sr.expires_at <= (CURRENT_TIMESTAMP + interval '48 hours')"
    elif filter_mode in ("consumed", "released", "expired"):
        where += f" AND LOWER(sr.reservation_status) = '{filter_mode}'"

    rows = fetch_records(
        f"""
        SELECT
            sr.id, sr.request_id, u.name AS emp_name,
            COALESCE(e.employee_code, u.employee_id, '—') AS emp_code,
            v.sku, p.product_name, so.size_label,
            sr.reserved_quantity, sr.reservation_status,
            sr.reserved_at, sr.expires_at, sr.release_reason
        FROM stock_reservations sr
        JOIN uniform_requests ur ON ur.id = sr.request_id
        JOIN users u ON u.id = ur.user_id
        LEFT JOIN employees e ON e.user_id = ur.user_id
        JOIN uniform_variants v ON v.id = sr.variant_id
        JOIN uniform_products p ON p.id = v.product_id
        JOIN size_options so ON so.id = v.size_option_id
        {where}
        ORDER BY sr.reserved_at DESC, sr.id DESC
        """
    )
    now = datetime.now(timezone.utc)
    result = []
    for r in rows:
        exp_at = r[10]
        remaining_str = "No expiry"
        is_expired_pending = False
        if exp_at is not None:
            exp_utc = exp_at if exp_at.tzinfo else exp_at.replace(tzinfo=timezone.utc)
            delta = exp_utc - now
            if delta.total_seconds() <= 0:
                remaining_str = "Expired"
                is_expired_pending = r[8] == "Active"
            else:
                days = delta.days
                hours = delta.seconds // 3600
                remaining_str = f"{days}d {hours}h"

        result.append({
            "id": r[0],
            "reservation_ref": f"RES-{r[0]:03d}",
            "request_id": r[1],
            "request_ref": f"REQ-{r[1]:03d}",
            "employee_name": r[2],
            "employee_code": r[3],
            "sku": r[4],
            "product_name": r[5],
            "size_label": r[6],
            "reserved_quantity": int(r[7]),
            "reservation_status": r[8],
            "status_class": r[8].lower(),
            "reserved_at": r[9].strftime("%Y-%m-%d %H:%M") if r[9] else "",
            "expires_at": exp_at.strftime("%Y-%m-%d %H:%M") if exp_at else "—",
            "remaining_duration": remaining_str,
            "is_active": r[8] == "Active",
            "is_expired_pending": is_expired_pending,
            "release_reason": r[11] or "",
        })
    return result


def release_reservation(reservation_id, actor_user_id, reason, new_request_status="Cancelled"):
    try:
        db.session.execute(
            text("CALL public.sp_release_stock_reservation(:rid, :uid, :reason, :req_st)"),
            {
                "rid": int(reservation_id),
                "uid": int(actor_user_id) if actor_user_id is not None else None,
                "reason": (reason or "").strip(),
                "req_st": new_request_status,
            },
        )
        db.session.commit()
        return True, "Stock reservation released successfully."
    except Exception as exc:
        db.session.rollback()
        msg = str(getattr(exc, "orig", exc)).splitlines()[0]
        return False, msg


def expire_due_reservations(batch_size=50, dry_run=False, actor_user_id=None):
    """Safely expire due Active reservations using FOR UPDATE SKIP LOCKED for concurrent workers."""
    limit_val = max(int(batch_size), 1)
    if dry_run:
        due = fetch_records(
            """
            SELECT id, request_id, variant_id, reserved_quantity, expires_at
            FROM stock_reservations
            WHERE reservation_status = 'Active'
              AND expires_at IS NOT NULL
              AND expires_at <= CURRENT_TIMESTAMP
            ORDER BY expires_at ASC
            LIMIT :lim
            """,
            {"lim": limit_val},
        )
        return {
            "dry_run": True,
            "due_count": len(due),
            "expired_count": 0,
            "items": [{"reservation_id": r[0], "request_id": r[1], "qty": r[3], "expires_at": str(r[4])} for r in due],
        }

    expired_ids = []
    try:
        # Lock candidate IDs with SKIP LOCKED so concurrent workers never block or double-expire
        due_ids = db.session.execute(
            text(
                """
                SELECT id
                FROM stock_reservations
                WHERE reservation_status = 'Active'
                  AND expires_at IS NOT NULL
                  AND expires_at <= CURRENT_TIMESTAMP
                ORDER BY expires_at ASC
                LIMIT :lim
                FOR UPDATE SKIP LOCKED
                """
            ),
            {"lim": limit_val},
        ).scalars().all()

        for res_id in due_ids:
            db.session.execute(
                text("CALL public.sp_expire_stock_reservation(:rid, :uid)"),
                {"rid": int(res_id), "uid": int(actor_user_id) if actor_user_id is not None else None},
            )
            expired_ids.append(int(res_id))

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return {
        "dry_run": False,
        "due_count": len(expired_ids),
        "expired_count": len(expired_ids),
        "expired_ids": expired_ids,
    }


def get_active_reservation_for_request(request_id):
    rows = fetch_records(
        """
        SELECT id, reserved_quantity, reservation_status, reserved_at, expires_at
        FROM stock_reservations
        WHERE request_id = :rid AND reservation_status = 'Active'
        LIMIT 1
        """,
        {"rid": int(request_id)},
    )
    if not rows:
        return None
    r = rows[0]
    return {
        "id": r[0],
        "reserved_quantity": int(r[1]),
        "reservation_status": r[2],
        "reserved_at": r[3].strftime("%Y-%m-%d %H:%M") if r[3] else "",
        "expires_at": r[4].strftime("%Y-%m-%d %H:%M") if r[4] else "No expiry",
    }
