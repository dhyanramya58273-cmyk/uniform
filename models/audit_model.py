import json
import math
from datetime import date
from sqlalchemy import text
from models import db, fetch_records


def _parse_date(val):
    if not val:
        return None
    try:
        return date.fromisoformat(val.strip()).isoformat()
    except ValueError:
        return None


def get_audit_logs_paginated(
    search="",
    date_from="",
    date_to="",
    action="",
    entity_type="",
    actor_user_id="",
    page=1,
    per_page=15,
):
    where = "WHERE 1=1"
    params = {}
    if search and search.strip():
        params["q"] = f"%{search.strip()}%"
        where += " AND (LOWER(al.entity_id) LIKE LOWER(:q) OR LOWER(al.entity_type) LIKE LOWER(:q) OR LOWER(COALESCE(u.name,'')) LIKE LOWER(:q))"
    d_from = _parse_date(date_from)
    if d_from:
        params["dfrom"] = d_from
        where += " AND al.created_at >= CAST(:dfrom AS timestamptz)"
    d_to = _parse_date(date_to)
    if d_to:
        params["dto"] = d_to
        where += " AND al.created_at < (CAST(:dto AS timestamptz) + interval '1 day')"
    if action in ("INSERT", "UPDATE", "DELETE"):
        params["act"] = action
        where += " AND al.action = :act"
    if entity_type and entity_type.strip():
        params["etype"] = entity_type.strip()
        where += " AND al.entity_type = :etype"
    if actor_user_id:
        try:
            params["auid"] = int(actor_user_id)
            where += " AND al.actor_user_id = :auid"
        except (TypeError, ValueError):
            pass

    total = int(
        fetch_records(
            f"SELECT COUNT(*) FROM audit_logs al LEFT JOIN users u ON u.id = al.actor_user_id {where}",
            params,
        )[0][0]
    )
    total_pages = max(math.ceil(total / per_page), 1)
    page_num = min(max(int(page or 1), 1), total_pages)
    offset = (page_num - 1) * per_page

    has_ws_cols = bool(
        fetch_records(
            """
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'audit_logs'
              AND column_name = 'effective_workspace'
            """
        )
    )
    ws_select = (
        "al.effective_workspace, al.on_behalf_of_user_id, obh.name AS on_behalf_name, e_obh.employee_code AS on_behalf_code"
        if has_ws_cols
        else "NULL::TEXT AS effective_workspace, NULL::INTEGER AS on_behalf_of_user_id, NULL::TEXT AS on_behalf_name, NULL::TEXT AS on_behalf_code"
    )
    ws_join = (
        "LEFT JOIN users obh ON obh.id = al.on_behalf_of_user_id "
        "LEFT JOIN employees e_obh ON e_obh.user_id = al.on_behalf_of_user_id"
        if has_ws_cols
        else ""
    )

    rows = fetch_records(
        f"""
        SELECT
            al.id, al.created_at, COALESCE(u.name, 'Database (' || al.actor_database_role || ')') AS actor_name,
            COALESCE(u.role, al.actor_database_role) AS actor_role,
            al.action, al.entity_type, al.entity_id,
            al.old_values, al.new_values, al.source, al.correlation_id,
            {ws_select}
        FROM audit_logs al
        LEFT JOIN users u ON u.id = al.actor_user_id
        {ws_join}
        {where}
        ORDER BY al.created_at DESC, al.id DESC
        LIMIT :lim OFFSET :off
        """,
        {**params, "lim": per_page, "off": offset},
    )
    items = []
    for r in rows:
        old_v = r[7] if isinstance(r[7], dict) else (json.loads(r[7]) if r[7] else None)
        new_v = r[8] if isinstance(r[8], dict) else (json.loads(r[8]) if r[8] else None)
        changed_fields = sorted(set((old_v or {}).keys()) | set((new_v or {}).keys()))
        items.append({
            "id": r[0],
            "created_at": r[1].strftime("%Y-%m-%d %H:%M:%S") if r[1] else "",
            "actor_name": r[2],
            "actor_role": r[3],
            "action": r[4],
            "entity_type": r[5],
            "entity_id": r[6] or "—",
            "changed_fields": ", ".join(changed_fields) if changed_fields else "—",
            "old_values": json.dumps(old_v, indent=2, default=str) if old_v else "",
            "new_values": json.dumps(new_v, indent=2, default=str) if new_v else "",
            "source": r[9],
            "correlation_id": r[10] or "—",
            "effective_workspace": r[11] or "—",
            "on_behalf_of_user_id": r[12],
            "on_behalf_of_name": r[13] or "",
            "on_behalf_of_code": r[14] or "",
        })
    return {
        "items": items,
        "total": total,
        "page": page_num,
        "total_pages": total_pages,
    }


def get_active_stock_alerts():
    rows = fetch_records(
        """
        SELECT
            alert_id, variant_id, product_name, sku, size_label, category_name,
            current_stock, reorder_threshold, alert_severity, alert_status, first_detected_at
        FROM public.v_low_stock_variants
        ORDER BY first_detected_at DESC, alert_id DESC
        """
    )
    return [
        {
            "alert_id": r[0],
            "variant_id": r[1],
            "product_name": r[2],
            "sku": r[3],
            "size_label": r[4],
            "category_name": r[5],
            "current_stock": int(r[6]),
            "reorder_threshold": int(r[7]),
            "alert_severity": r[8],
            "alert_status": r[9],
            "first_detected_at": r[10].strftime("%Y-%m-%d %H:%M") if r[10] else "",
        }
        for r in rows
    ]


def get_unread_notification_count(user_id):
    if not user_id:
        return 0
    try:
        return int(
            fetch_records(
                "SELECT COUNT(*) FROM notifications WHERE recipient_user_id = :uid AND read_at IS NULL",
                {"uid": int(user_id)},
            )[0][0]
        )
    except Exception:
        return 0


def get_notifications_paginated(user_id, filter_mode="all", page=1, per_page=10):
    where = "WHERE recipient_user_id = :uid"
    params = {"uid": int(user_id)}
    if filter_mode == "unread":
        where += " AND read_at IS NULL"
    elif filter_mode == "read":
        where += " AND read_at IS NOT NULL"

    total = int(fetch_records(f"SELECT COUNT(*) FROM notifications {where}", params)[0][0])
    total_pages = max(math.ceil(total / per_page), 1)
    page_num = min(max(int(page or 1), 1), total_pages)
    offset = (page_num - 1) * per_page

    rows = fetch_records(
        f"""
        SELECT id, notification_type, title, message, related_entity_type, related_entity_id, created_at, read_at
        FROM notifications
        {where}
        ORDER BY created_at DESC, id DESC
        LIMIT :lim OFFSET :off
        """,
        {**params, "lim": per_page, "off": offset},
    )
    items = [
        {
            "id": r[0],
            "notification_type": r[1],
            "title": r[2],
            "message": r[3],
            "related_entity_type": r[4],
            "related_entity_id": r[5],
            "created_at": r[6].strftime("%Y-%m-%d %H:%M") if r[6] else "",
            "is_read": r[7] is not None,
        }
        for r in rows
    ]
    return {"items": items, "total": total, "page": page_num, "total_pages": total_pages}


def mark_notification_read(notif_id, user_id):
    try:
        res = db.session.execute(
            text(
                "UPDATE notifications SET read_at = COALESCE(read_at, CURRENT_TIMESTAMP) "
                "WHERE id = :id AND recipient_user_id = :uid"
            ),
            {"id": int(notif_id), "uid": int(user_id)},
        )
        db.session.commit()
        return res.rowcount == 1
    except Exception:
        db.session.rollback()
        raise


def mark_all_notifications_read(user_id):
    try:
        db.session.execute(
            text(
                "UPDATE notifications SET read_at = CURRENT_TIMESTAMP "
                "WHERE recipient_user_id = :uid AND read_at IS NULL"
            ),
            {"uid": int(user_id)},
        )
        db.session.commit()
        return True
    except Exception:
        db.session.rollback()
        raise
