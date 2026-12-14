from datetime import date
from models import fetch_records, insert_record
from models.uniform_model import get_uniform_records


def _data(row, names):
    # Access rows positionally so dictionary keys remain stable across SQLAlchemy versions.
    return {name: row[index] for index, name in enumerate(names)}


def get_staff_dashboard_stats(user_id):
    total = fetch_records(
        "SELECT COUNT(*) FROM uniform_requests WHERE user_id=:id", {"id": int(user_id)}
    )[0][0]
    approved = fetch_records(
        "SELECT COUNT(*) FROM uniform_requests WHERE user_id=:id AND status='Approved'",
        {"id": int(user_id)},
    )[0][0]
    completed = fetch_records(
        "SELECT COUNT(*) FROM uniform_requests WHERE user_id=:id AND status='Completed'",
        {"id": int(user_id)},
    )[0][0]
    active = fetch_records(
        "SELECT COUNT(*) FROM uniform_requests WHERE user_id=:id AND status NOT IN ('Rejected','Completed')",
        {"id": int(user_id)},
    )[0][0]
    return {
        "total_requests": total,
        "approved_requests": approved,
        "completed_requests": completed,
        "active_requests": active,
    }


def get_current_uniform_request_status(user_id):
    rows = fetch_records(
        "SELECT ur.id, u.uniform_name, ur.request_date, ur.status "
        "FROM uniform_requests ur JOIN uniforms u ON ur.uniform_id=u.id "
        "WHERE ur.user_id=:id AND ur.status IN ('Pending','Approved') "
        "ORDER BY ur.request_date DESC, ur.id DESC",
        {"id": int(user_id)},
    )
    result = []
    for row in rows:
        data = _data(row, ["id", "uniform_name", "request_date", "status"])
        status = data["status"]
        result.append({
            "request_id": f"REQ-{data['id']:03d}",
            "uniform_name": data["uniform_name"],
            "request_date": str(data["request_date"]),
            "status_label": status,
            "status_class": str(status).lower().replace(" ", "-"),
        })
    return result


def get_uniform_options_for_request():
    rows = fetch_records(
        "SELECT id, uniform_name, size FROM uniforms "
        "WHERE status IN ('Active','Available') AND quantity > 0 "
        "ORDER BY uniform_name"
    )
    return [{
        "id": row.id if hasattr(row, "id") else row[0],
        "uniform_name": row.uniform_name if hasattr(row, "uniform_name") else row[1],
        "size": row.size if hasattr(row, "size") else row[2],
    } for row in rows]


def validate_uniform_request_form(form_data):
    reason = (form_data.get("request_reason") or "").strip()
    if not reason:
        return False, "Request reason is required."
    uniform_id = (form_data.get("uniform_id") or "").strip()
    if not uniform_id:
        return False, "Please select a uniform."
    rows = fetch_records(
        "SELECT id FROM uniforms WHERE id=:id AND quantity>0 "
        "AND status IN ('Active','Available')",
        {"id": int(uniform_id)},
    )
    if not rows:
        return False, "Selected uniform is not available."
    return True, None


def insert_uniform_request(user_id, uniform_id, request_reason):
    return insert_record(
        "INSERT INTO uniform_requests "
        "(user_id, uniform_id, request_date, request_reason, status) "
        "VALUES (:user_id, :uniform_id, :request_date, :request_reason, 'Pending') "
        "RETURNING id",
        {
            "user_id": int(user_id),
            "uniform_id": int(uniform_id),
            "request_date": date.today().isoformat(),
            "request_reason": request_reason.strip(),
        },
    )


def get_staff_my_requests(user_id):
    rows = fetch_records(
        "SELECT ur.id, u.uniform_name, ur.request_reason, ur.request_date, ur.status "
        "FROM uniform_requests ur JOIN uniforms u ON ur.uniform_id=u.id "
        "WHERE ur.user_id=:id "
        "ORDER BY ur.request_date DESC, ur.id ASC",
        {"id": int(user_id)},
    )
    result = []
    for row in rows:
        data = _data(row, ["id", "uniform_name", "request_reason", "request_date", "status"])
        status = data["status"]
        result.append({
            "id": data["id"],
            "request_id": f"REQ-{data['id']:03d}",
            "uniform_name": data["uniform_name"],
            "reason": data["request_reason"] or "",
            "request_reason": data["request_reason"] or "",
            "request_date": str(data["request_date"]),
            "status_label": status,
            "status_class": str(status).lower().replace(" ", "-"),
        })
    return result


def get_staff_request_history(user_id, date_filter="", status_filter="all"):
    sql = (
        "SELECT ur.id, u.uniform_name, ur.request_date, ur.issued_date, ur.status "
        "FROM uniform_requests ur JOIN uniforms u ON ur.uniform_id=u.id "
        "WHERE ur.user_id=:id"
    )
    params = {"id": int(user_id)}
    if date_filter:
        sql += " AND ur.request_date=:date_filter"
        params["date_filter"] = date_filter
    if status_filter and status_filter.lower() != "all":
        sql += " AND ur.status=:status_filter"
        params["status_filter"] = status_filter
    sql += " ORDER BY ur.request_date DESC, ur.id ASC"
    rows = fetch_records(sql, params)
    result = []
    for row in rows:
        data = _data(row, ["id", "uniform_name", "request_date", "issued_date", "status"])
        status = data["status"]
        result.append({
            "uniform_name": data["uniform_name"],
            "request_date": str(data["request_date"]),
            "issued_date": str(data["issued_date"]) if data["issued_date"] else "—",
            "status_label": status,
            "status_class": str(status).lower().replace(" ", "-"),
        })
    return result
