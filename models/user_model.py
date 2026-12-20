from werkzeug.security import check_password_hash
from models import fetch_records


def get_user_by_email(email):
    rows = fetch_records(
        """
        SELECT u.id, u.name, u.email, u.password, u.role, u.employee_id,
               COALESCE(u.is_active, TRUE) AS is_active, e.employment_status
        FROM users u
        LEFT JOIN employees e ON e.user_id = u.id
        WHERE LOWER(u.email) = LOWER(:email)
        """,
        {"email": (email or "").strip().lower()},
    )
    return rows[0] if rows else None


def authenticate_user(email, password):
    row = get_user_by_email(email)
    if not row or not check_password_hash(row[3], password):
        return None, "invalid"
    user_active = bool(row[6])
    emp_status = row[7]
    if not user_active or (emp_status is not None and emp_status != "Active"):
        return None, "inactive"
    return {
        "id": row[0],
        "name": row[1],
        "email": row[2],
        "role": row[4],
    }, "ok"
