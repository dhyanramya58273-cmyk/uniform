from sqlalchemy import text
from models import db, fetch_records


def get_employee_profile_by_user_id(user_id):
    rows = fetch_records(
        """
        SELECT
            e.id, e.employee_code, e.full_name, e.phone_number, e.joining_date,
            e.employment_type, e.employment_status,
            d.department_name, des.designation_name, u.email, u.role
        FROM employees e
        JOIN users u ON u.id = e.user_id
        LEFT JOIN departments d ON d.id = e.department_id
        LEFT JOIN designations des ON des.id = e.designation_id
        WHERE e.user_id = :uid
        """,
        {"uid": int(user_id)},
    )
    if not rows:
        return None
    r = rows[0]
    return {
        "employee_id": r[0],
        "employee_code": r[1],
        "full_name": r[2],
        "phone_number": r[3] or "",
        "joining_date": str(r[4]) if r[4] else "—",
        "employment_type": r[5],
        "employment_status": r[6],
        "department_name": r[7] or "Not Assigned",
        "designation_name": r[8] or "Not Assigned",
        "email": r[9],
        "role": r[10],
    }


def update_own_profile(user_id, full_name, phone_number):
    name_clean = (full_name or "").strip()
    if not name_clean:
        return False, "Full name is required."
    try:
        res = db.session.execute(
            text(
                "UPDATE employees SET full_name = :n, phone_number = :p, updated_at = CURRENT_TIMESTAMP "
                "WHERE user_id = :uid"
            ),
            {"n": name_clean, "p": (phone_number or "").strip() or None, "uid": int(user_id)},
        )
        if res.rowcount != 1:
            db.session.rollback()
            return False, "Employee profile not found."
        db.session.execute(
            text("UPDATE users SET name = :n WHERE id = :uid"),
            {"n": name_clean, "uid": int(user_id)},
        )
        db.session.commit()
        return True, "Profile updated successfully."
    except Exception:
        db.session.rollback()
        raise


def get_employee_size_profiles(user_id):
    rows = fetch_records(
        """
        SELECT
            c.id AS category_id, c.name AS category_name,
            sp.size_option_id, so.size_label, sp.measurements, sp.updated_at
        FROM employees e
        CROSS JOIN categories c
        LEFT JOIN employee_size_profiles sp ON sp.employee_id = e.id AND sp.category_id = c.id
        LEFT JOIN size_options so ON so.id = sp.size_option_id
        WHERE e.user_id = :uid AND c.active = TRUE
        ORDER BY c.id ASC
        """,
        {"uid": int(user_id)},
    )
    return [
        {
            "category_id": r[0],
            "category_name": r[1],
            "size_option_id": r[2],
            "size_label": r[3] or "",
            "measurements": r[4] or "",
            "updated_at": r[5].strftime("%Y-%m-%d %H:%M") if r[5] else "Not set",
        }
        for r in rows
    ]


def get_preferred_sizes_map(user_id):
    """Return {category_id: {'size_option_id': id, 'size_label': label}} for the logged-in employee."""
    rows = fetch_records(
        """
        SELECT sp.category_id, sp.size_option_id, so.size_label
        FROM employee_size_profiles sp
        JOIN employees e ON e.id = sp.employee_id
        JOIN size_options so ON so.id = sp.size_option_id
        WHERE e.user_id = :uid
        """,
        {"uid": int(user_id)},
    )
    return {
        int(r[0]): {"size_option_id": int(r[1]), "size_label": r[2]}
        for r in rows
    }


def save_employee_size_preference(user_id, category_id, size_option_id, measurements=""):
    try:
        cid = int(category_id)
        sid = int(size_option_id)
    except (TypeError, ValueError):
        return False, "Invalid category or size option."

    emp_rows = fetch_records("SELECT id FROM employees WHERE user_id = :uid", {"uid": int(user_id)})
    if not emp_rows:
        return False, "Employee profile not found."
    emp_id = emp_rows[0][0]

    # Verify size belongs to category and both are active
    valid_size = fetch_records(
        """
        SELECT so.id
        FROM size_options so
        JOIN categories c ON c.id = so.category_id
        WHERE so.id = :sid AND so.category_id = :cid AND so.active = TRUE AND c.active = TRUE
        """,
        {"sid": sid, "cid": cid},
    )
    if not valid_size:
        return False, "Selected size does not belong to this category or is inactive."

    try:
        db.session.execute(
            text(
                """
                INSERT INTO employee_size_profiles (employee_id, category_id, size_option_id, measurements, updated_at)
                VALUES (:eid, :cid, :sid, :meas, CURRENT_TIMESTAMP)
                ON CONFLICT (employee_id, category_id)
                DO UPDATE SET
                    size_option_id = EXCLUDED.size_option_id,
                    measurements = EXCLUDED.measurements,
                    updated_at = CURRENT_TIMESTAMP
                """
            ),
            {
                "eid": emp_id,
                "cid": cid,
                "sid": sid,
                "meas": (measurements or "").strip() or None,
            },
        )
        db.session.commit()
        return True, "Size preference saved."
    except Exception:
        db.session.rollback()
        raise
