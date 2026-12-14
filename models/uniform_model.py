from models import fetch_records, insert_record, update_record, delete_record


SIZE_OPTIONS = ["S", "M", "L", "XL"]
CATEGORY_OPTIONS = ["Shirt", "Trousers", "Jacket", "Safety Gear", "Other"]
STATUS_OPTIONS = ["Active", "Inactive"]


def validate_uniform_form(form_data, exclude_uniform_id=None):
    uniform_name = (form_data.get("uniform_name") or "").strip()
    size = (form_data.get("size") or "").strip()
    category = (form_data.get("category") or "").strip()
    quantity = (form_data.get("quantity") or "").strip()
    status = (form_data.get("status") or "").strip()

    if not uniform_name:
        return False, "Uniform name is required."
    if not size:
        return False, "Size is required."
    if not category:
        return False, "Category is required."
    if not quantity:
        return False, "Quantity is required."
    try:
        quantity_number = int(quantity)
    except (TypeError, ValueError):
        quantity_number = 0
    if quantity_number < 1:
        return False, "Quantity must be at least 1."
    if not status:
        return False, "Status is required."
    if size not in SIZE_OPTIONS:
        return False, "Please select a valid size."
    if category not in CATEGORY_OPTIONS:
        return False, "Please select a valid category."
    if status not in STATUS_OPTIONS:
        return False, "Please select a valid status."
    if uniform_name_exists(uniform_name, exclude_uniform_id):
        return False, "Uniform name already exists."
    return True, None


def uniform_name_exists(uniform_name, exclude_uniform_id=None):
    params = {"uniform_name": uniform_name.strip()}
    sql = "SELECT id FROM uniforms WHERE LOWER(uniform_name) = LOWER(:uniform_name)"
    if exclude_uniform_id is not None:
        sql += " AND id != :exclude_uniform_id"
        params["exclude_uniform_id"] = int(exclude_uniform_id)
    sql += " LIMIT 1"
    return bool(fetch_records(sql, params))


def insert_uniform_record(uniform_name, size, category, quantity, status):
    return insert_record(
        "INSERT INTO uniforms (uniform_name, size, category, quantity, status) "
        "VALUES (:uniform_name, :size, :category, :quantity, :status) "
        "RETURNING id",
        {
            "uniform_name": uniform_name.strip(),
            "size": size,
            "category": category,
            "quantity": int(quantity),
            "status": status,
        },
    )


def get_uniform_records(search="", size_filter="", status_filter=""):
    sql = "SELECT id, uniform_name, size, category, quantity, status FROM uniforms WHERE 1=1"
    params = {}
    if search:
        params["search1"] = f"%{search.strip()}%"
        params["search2"] = f"%{search.strip()}%"
        sql += " AND (LOWER(uniform_name) LIKE LOWER(:search1) OR LOWER(category) LIKE LOWER(:search2))"
    if size_filter:
        sql += " AND size = :size"
        params["size"] = size_filter
    if status_filter:
        sql += " AND status = :status"
        params["status"] = status_filter
    sql += " ORDER BY id"
    rows = fetch_records(sql, params)
    result = []
    for row in rows:
        status = row.status if hasattr(row, "status") else row[5]
        status_class = str(status).lower().replace(" ", "-")
        result.append({
            "id": row.id if hasattr(row, "id") else row[0],
            "uniform_name": row.uniform_name if hasattr(row, "uniform_name") else row[1],
            "size": row.size if hasattr(row, "size") else row[2],
            "category": row.category if hasattr(row, "category") else row[3],
            "quantity": row.quantity if hasattr(row, "quantity") else row[4],
            "status": status,
            "status_label": status,
            "status_class": status_class,
        })
    return result


def get_uniform_by_id(uniform_id):
    rows = fetch_records(
        "SELECT id, uniform_name, size, category, quantity, status "
        "FROM uniforms WHERE id = :id",
        {"id": int(uniform_id)},
    )
    if not rows:
        return None
    row = rows[0]
    return {
        "id": row.id if hasattr(row, "id") else row[0],
        "uniform_name": row.uniform_name if hasattr(row, "uniform_name") else row[1],
        "size": row.size if hasattr(row, "size") else row[2],
        "category": row.category if hasattr(row, "category") else row[3],
        "quantity": row.quantity if hasattr(row, "quantity") else row[4],
        "status": row.status if hasattr(row, "status") else row[5],
    }


def update_uniform_record(uniform_id, uniform_name, size, category, quantity, status):
    return update_record(
        "UPDATE uniforms SET uniform_name=:uniform_name, size=:size, category=:category, "
        "quantity=:quantity, status=:status WHERE id=:id",
        {
            "id": int(uniform_id),
            "uniform_name": uniform_name.strip(),
            "size": size,
            "category": category,
            "quantity": int(quantity),
            "status": status,
        },
    )


def uniform_has_active_request_workflow(uniform_id):
    rows = fetch_records(
        "SELECT id FROM uniform_requests "
        "WHERE uniform_id = :id AND status != 'Rejected'",
        {"id": int(uniform_id)},
    )
    return bool(rows)


def delete_uniform_record(uniform_id):
    if get_uniform_by_id(uniform_id) is None:
        return False, "Uniform not found."
    if uniform_has_active_request_workflow(uniform_id):
        return False, "Cannot delete uniform with active request workflow. Set it to Inactive instead."
    delete_record("DELETE FROM uniforms WHERE id = :id", {"id": int(uniform_id)})
    return True, "Uniform deleted successfully."
