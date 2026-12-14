from datetime import date
from sqlalchemy import text
from models import db, fetch_records, update_record


def _row(row, mapping=None):
    if mapping:
        return {name: row[index] for index, name in enumerate(mapping)}
    if hasattr(row, "_mapping"):
        return dict(row._mapping)
    return dict(row)


def get_supervisor_dashboard_stats():
    total = fetch_records("SELECT COUNT(*) AS count FROM uniforms")[0][0]
    available = fetch_records(
        "SELECT COUNT(*) AS count FROM uniforms WHERE status = 'Available' AND quantity > 0"
    )[0][0]
    pending = fetch_records(
        "SELECT COUNT(*) AS count FROM uniform_requests WHERE status = 'Pending'"
    )[0][0]
    active = fetch_records(
        "SELECT COUNT(*) AS count FROM uniform_requests WHERE status != 'Rejected'"
    )[0][0]
    return {
        "total_uniforms": total,
        "available_uniforms": available,
        "pending_requests": pending,
        "active_requests": active,
    }


def get_recent_uniform_requests(limit=5):
    limit = max(int(limit), 1)
    rows = fetch_records(
        "SELECT ur.id, u.uniform_name, s.name, ur.request_date, ur.status "
        "FROM uniform_requests ur "
        "JOIN users s ON ur.user_id = s.id "
        "JOIN uniforms u ON ur.uniform_id = u.id "
        "ORDER BY ur.request_date DESC, ur.id DESC "
        f"LIMIT {limit}"
    )
    result = []
    for row in rows:
        data = _row(row, ["request_id_raw", "uniform_name", "staff_name", "request_date", "status"])
        request_id_raw = data["request_id_raw"]
        status = data["status"]
        result.append({
            "request_id": f"REQ-{request_id_raw:03d}",
            "uniform_name": data["uniform_name"],
            "staff_name": data["staff_name"],
            "request_date": str(data["request_date"]),
            "status_label": status,
            "status_class": str(status).lower().replace(" ", "-"),
        })
    return result


def get_supervisor_requests_list():
    rows = fetch_records(
        "SELECT ur.id, u.uniform_name, s.name, ur.request_reason, ur.request_date, ur.status "
        "FROM uniform_requests ur JOIN users s ON ur.user_id=s.id "
        "JOIN uniforms u ON ur.uniform_id=u.id ORDER BY ur.request_date DESC, ur.id DESC"
    )
    result = []
    for row in rows:
        data = _row(row, ["id", "uniform_name", "staff_name", "request_reason", "request_date", "status"])
        status = data["status"]
        result.append({
            "id": data["id"],
            "request_id": f"REQ-{data['id']:03d}",
            "uniform_name": data["uniform_name"],
            "staff_name": data["staff_name"],
            "reason": data["request_reason"] or "",
            "request_reason": data["request_reason"] or "",
            "request_date": str(data["request_date"]),
            "status": status,
            "status_label": status,
            "status_class": str(status).lower().replace(" ", "-"),
            "is_pending": status == "Pending",
        })
    return result


def get_uniform_request_by_id(request_id):
    rows = fetch_records(
        "SELECT ur.id, ur.user_id, ur.uniform_id, ur.request_reason, ur.request_date, "
        "ur.status, ur.issued_date, u.uniform_name, u.quantity, s.name "
        "FROM uniform_requests ur JOIN users s ON ur.user_id=s.id "
        "JOIN uniforms u ON ur.uniform_id=u.id WHERE ur.id=:id",
        {"id": int(request_id)},
    )
    if not rows:
        return None
    row = rows[0]
    data = _row(row, ["id", "user_id", "uniform_id", "request_reason", "request_date",
                      "status", "issued_date", "uniform_name", "quantity", "staff_name"])
    return data


def review_uniform_request(request_id):
    item = get_uniform_request_by_id(request_id)
    if not item:
        return False, "Uniform request not found."
    if item["status"] == "Completed":
        return False, "Completed requests cannot be modified."
    if item["status"] != "Pending":
        return False, "Uniform request cannot be reviewed in its current status."
    update_record("UPDATE uniform_requests SET status='Under Review' WHERE id=:id", {"id": int(request_id)})
    return True, "Request is now under review."


def approve_uniform_request(request_id):
    item = get_uniform_request_by_id(request_id)
    if not item:
        return False, "Uniform request not found."
    if item["status"] == "Completed":
        return False, "Completed requests cannot be modified."
    if item["status"] not in ("Pending", "Under Review"):
        return False, "Uniform request cannot be approved in its current status."
    update_record("UPDATE uniform_requests SET status='Approved' WHERE id=:id", {"id": int(request_id)})
    return True, "Request approved successfully."


def reject_uniform_request(request_id):
    item = get_uniform_request_by_id(request_id)
    if not item:
        return False, "Uniform request not found."
    if item["status"] == "Completed":
        return False, "Completed requests cannot be modified."
    if item["status"] not in ("Pending", "Under Review"):
        return False, "Uniform request cannot be rejected in its current status."
    update_record("UPDATE uniform_requests SET status='Rejected' WHERE id=:id", {"id": int(request_id)})
    return True, "Request rejected successfully."


def get_uniform_processing_list():
    rows = fetch_records(
        "SELECT ur.id, u.uniform_name, s.name, u.quantity, ur.issued_date, ur.status "
        "FROM uniform_requests ur JOIN users s ON ur.user_id=s.id "
        "JOIN uniforms u ON ur.uniform_id=u.id "
        "WHERE ur.status IN ('Approved','Issued') "
        "ORDER BY ur.request_date DESC, ur.id ASC"
    )
    result = []
    for row in rows:
        data = _row(row, ["id", "uniform_name", "staff_name", "quantity", "issued_date", "status"])
        status = data["status"]
        result.append({
            "id": data["id"],
            "request_id": f"REQ-{data['id']:03d}",
            "uniform_name": data["uniform_name"],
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


def issue_uniform_request(request_id):
    req_id = int(request_id)
    try:
        req_row = db.session.execute(
            text(
                "SELECT id, uniform_id, status "
                "FROM uniform_requests "
                "WHERE id = :id "
                "FOR UPDATE"
            ),
            {"id": req_id},
        ).first()

        if not req_row:
            db.session.rollback()
            return False, "Uniform request not found."

        status = req_row[2]
        if status == "Completed":
            db.session.rollback()
            return False, "Completed requests cannot be modified."
        if status != "Approved":
            db.session.rollback()
            return False, "Uniform request cannot be issued in its current status."

        uniform_id = int(req_row[1])
        uniform_row = db.session.execute(
            text(
                "SELECT id, quantity "
                "FROM uniforms "
                "WHERE id = :uniform_id "
                "FOR UPDATE"
            ),
            {"uniform_id": uniform_id},
        ).first()

        if not uniform_row or int(uniform_row[1]) <= 0:
            db.session.rollback()
            return False, "Cannot issue uniform: insufficient quantity available."

        req_updated = db.session.execute(
            text(
                "UPDATE uniform_requests "
                "SET status = 'Issued', issued_date = :issued_date "
                "WHERE id = :id AND status = 'Approved'"
            ),
            {"issued_date": date.today().isoformat(), "id": req_id},
        )
        uni_updated = db.session.execute(
            text(
                "UPDATE uniforms "
                "SET quantity = quantity - 1 "
                "WHERE id = :uniform_id AND quantity > 0"
            ),
            {"uniform_id": uniform_id},
        )

        if req_updated.rowcount != 1 or uni_updated.rowcount != 1:
            db.session.rollback()
            return False, "Cannot issue uniform due to concurrent modification or insufficient stock."

        db.session.commit()
        return True, "Uniform issued successfully."
    except Exception:
        db.session.rollback()
        raise


def complete_uniform_request(request_id):
    item = get_uniform_request_by_id(request_id)
    if not item:
        return False, "Uniform request not found."
    if item["status"] == "Completed":
        return False, "Completed requests cannot be modified."
    if item["status"] != "Issued":
        return False, "Uniform request cannot be completed in its current status."
    update_record("UPDATE uniform_requests SET status='Completed' WHERE id=:id", {"id": int(request_id)})
    return True, "Distribution completed successfully."


def get_supervisor_request_history(date_filter="", status_filter="all"):
    sql = (
        "SELECT ur.id, u.uniform_name, s.name, ur.request_date, ur.issued_date, ur.status "
        "FROM uniform_requests ur JOIN users s ON ur.user_id=s.id "
        "JOIN uniforms u ON ur.uniform_id=u.id WHERE 1=1"
    )
    params = {}
    if date_filter:
        sql += " AND ur.request_date = :date_filter"
        params["date_filter"] = date_filter
    if status_filter and status_filter.lower() != "all":
        sql += " AND ur.status = :status_filter"
        params["status_filter"] = status_filter
    sql += " ORDER BY ur.request_date DESC, ur.id ASC"
    rows = fetch_records(sql, params)
    result = []
    for row in rows:
        data = _row(row, ["id", "uniform_name", "staff_name", "request_date", "issued_date", "status"])
        status = data["status"]
        result.append({
            "uniform_name": data["uniform_name"],
            "staff_name": data["staff_name"],
            "request_date": str(data["request_date"]),
            "issued_date": str(data["issued_date"]) if data["issued_date"] else "—",
            "status_label": status,
            "status_class": str(status).lower().replace(" ", "-"),
        })
    return result
