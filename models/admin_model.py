import math
import re
from datetime import date
from sqlalchemy import text
from werkzeug.security import generate_password_hash
from models import db, fetch_records


VALID_ROLES = ("Staff Member", "Store Supervisor", "Administrator")
VALID_EMP_TYPES = ("Permanent", "Contract", "Temporary")
VALID_EMP_STATUSES = ("Active", "Inactive", "Suspended")


def get_admin_dashboard_stats():
    # Single round trip for all scalar counters (each was a separate query before).
    (
        total_emp, active_emp, inactive_emp, suspended_emp, total_depts, total_supervisors,
        incomplete_profiles, active_policies, pending_exceptions, employees_without_policies,
        prod_count, var_count, stock_on_hand, stock_reserved, stock_available,
        pending_requests, total_distributions, has_alerts_tbl, has_po_tbl,
        dept_dist_rows, req_status_rows, cat_stock_rows, dept_demand_rows, daily_dist_rows,
    ) = fetch_records(
        """
        SELECT
            (SELECT COUNT(*) FROM employees),
            (SELECT COUNT(*) FROM employees WHERE employment_status = 'Active'),
            (SELECT COUNT(*) FROM employees WHERE employment_status = 'Inactive'),
            (SELECT COUNT(*) FROM employees WHERE employment_status = 'Suspended'),
            (SELECT COUNT(*) FROM departments WHERE is_active = TRUE),
            (SELECT COUNT(*) FROM users WHERE role = 'Store Supervisor' AND COALESCE(is_active, TRUE) = TRUE),
            (SELECT COUNT(*)
               FROM employees e
              WHERE e.employment_status = 'Active'
                AND (
                    e.department_id IS NULL
                    OR e.designation_id IS NULL
                    OR NOT EXISTS (SELECT 1 FROM employee_size_profiles sp WHERE sp.employee_id = e.id)
                )),
            (SELECT COUNT(*) FROM uniform_policies WHERE is_active = TRUE),
            (SELECT COUNT(*) FROM uniform_exception_requests WHERE status = 'Pending'),
            (SELECT COUNT(*)
               FROM employees e
              WHERE e.employment_status = 'Active'
                AND (
                    e.department_id IS NULL
                    OR NOT EXISTS (
                        SELECT 1
                        FROM department_uniform_eligibility d
                        JOIN uniform_policies p ON p.id = d.policy_id
                        WHERE d.department_id = e.department_id
                          AND d.is_eligible = TRUE
                          AND p.is_active = TRUE
                    )
                )),
            (SELECT COUNT(*) FROM uniform_products WHERE active = TRUE),
            (SELECT COUNT(*) FROM uniform_variants WHERE active = TRUE),
            (SELECT COALESCE(SUM(on_hand_quantity),0) FROM inventory),
            (SELECT COALESCE(SUM(reserved_quantity),0) FROM inventory),
            (SELECT COALESCE(SUM(on_hand_quantity - reserved_quantity),0) FROM inventory),
            (SELECT COUNT(*) FROM uniform_requests WHERE status IN ('Pending', 'Under Review')),
            (SELECT COUNT(*) FROM uniform_requests WHERE status IN ('Issued', 'Completed')),
            to_regclass('public.inventory_alerts') IS NOT NULL,
            to_regclass('public.purchase_orders') IS NOT NULL,
            -- Chart datasets (previously five separate round trips), returned as JSON row arrays.
            (SELECT COALESCE(json_agg(json_build_array(x.department_name, x.emp_count)
                                      ORDER BY x.emp_count DESC, x.department_name ASC), '[]')
               FROM (SELECT d.department_name, COUNT(e.id) AS emp_count
                       FROM departments d
                       LEFT JOIN employees e ON e.department_id = d.id
                      GROUP BY d.id, d.department_name) x),
            (SELECT COALESCE(json_agg(json_build_array(x.status, x.cnt) ORDER BY x.cnt DESC), '[]')
               FROM (SELECT status, COUNT(*) AS cnt FROM uniform_requests GROUP BY status) x),
            (SELECT COALESCE(json_agg(json_build_array(x.name, x.avail) ORDER BY x.avail DESC, x.name ASC), '[]')
               FROM (SELECT c.name, COALESCE(SUM(inv.on_hand_quantity - inv.reserved_quantity), 0) AS avail
                       FROM categories c
                       LEFT JOIN uniform_products p ON p.category_id = c.id AND p.active = TRUE
                       LEFT JOIN uniform_variants v ON v.product_id = p.id AND v.active = TRUE
                       LEFT JOIN inventory inv ON inv.variant_id = v.id
                      GROUP BY c.id, c.name) x),
            (SELECT COALESCE(json_agg(json_build_array(x.dept, x.req_cnt) ORDER BY x.req_cnt DESC), '[]')
               FROM (SELECT COALESCE(d.department_name, 'Unassigned') AS dept, COUNT(ur.id) AS req_cnt
                       FROM uniform_requests ur
                       LEFT JOIN employees e ON e.user_id = ur.user_id
                       LEFT JOIN departments d ON d.id = e.department_id
                      GROUP BY COALESCE(d.department_name, 'Unassigned')
                      ORDER BY req_cnt DESC
                      LIMIT 8) x),
            (SELECT COALESCE(json_agg(json_build_array(x.issued_date, x.cnt) ORDER BY x.issued_date DESC), '[]')
               FROM (SELECT issued_date, COUNT(*) AS cnt
                       FROM uniform_requests
                      WHERE issued_date IS NOT NULL
                      GROUP BY issued_date
                      ORDER BY issued_date DESC
                      LIMIT 7) x)
        """
    )[0]
    stock_totals = (stock_on_hand, stock_reserved, stock_available)

    low_stock_alerts = 0
    pending_po_count = 0
    if has_alerts_tbl or has_po_tbl:
        parts = [
            "(SELECT COUNT(*) FROM inventory_alerts WHERE alert_status = 'ACTIVE')" if has_alerts_tbl else "0",
            "(SELECT COUNT(*) FROM purchase_orders WHERE status IN ('Draft', 'Pending Approval', 'Approved', 'Ordered', 'Partially Received'))"
            if has_po_tbl else "0",
        ]
        low_stock_alerts, pending_po_count = fetch_records("SELECT " + ", ".join(parts))[0]

    return {
        "total_employees": total_emp,
        "active_employees": active_emp,
        "inactive_employees": inactive_emp,
        "suspended_employees": suspended_emp,
        "total_departments": total_depts,
        "total_supervisors": total_supervisors,
        "incomplete_size_profiles": incomplete_profiles,
        "active_policies": active_policies,
        "pending_exceptions": pending_exceptions,
        "employees_without_policies": employees_without_policies,
        "total_products": int(prod_count),
        "total_variants": int(var_count),
        "physical_stock": int(stock_totals[0] or 0),
        "reserved_stock": int(stock_totals[1] or 0),
        "available_stock": int(stock_totals[2] or 0),
        "pending_requests": int(pending_requests),
        "low_stock_alerts": int(low_stock_alerts),
        "total_distributions": int(total_distributions),
        "pending_purchase_orders": int(pending_po_count),
        "request_status_breakdown": [{"label": r[0], "value": int(r[1])} for r in req_status_rows],
        "category_availability": [{"label": r[0], "value": int(r[1])} for r in cat_stock_rows],
        "department_demand": [{"label": r[0], "value": int(r[1])} for r in dept_demand_rows],
        "daily_distributions": [{"label": str(r[0]), "value": int(r[1])} for r in reversed(daily_dist_rows)],
        "department_distribution": [
            {"department_name": r[0], "employee_count": int(r[1])} for r in dept_dist_rows
        ],
    }


# ---------------- Departments ----------------

def get_departments(status_filter=""):
    sql = """
        SELECT d.id, d.department_code, d.department_name, d.description, d.is_active,
               COUNT(e.id) AS employee_count
        FROM departments d
        LEFT JOIN employees e ON e.department_id = d.id
        WHERE 1=1
    """
    if status_filter == "active":
        sql += " AND d.is_active = TRUE"
    elif status_filter == "inactive":
        sql += " AND d.is_active = FALSE"
    sql += " GROUP BY d.id, d.department_code, d.department_name, d.description, d.is_active ORDER BY d.department_name ASC"
    rows = fetch_records(sql)
    return [
        {
            "id": r[0],
            "department_code": r[1],
            "department_name": r[2],
            "description": r[3] or "",
            "is_active": bool(r[4]),
            "employee_count": int(r[5]),
        }
        for r in rows
    ]


def create_department(code, name, description=""):
    code_clean = re.sub(r"[^A-Za-z0-9_-]+", "", (code or "").strip().upper())
    name_clean = (name or "").strip()
    if not code_clean or not name_clean:
        return False, "Department code and name are required.", None

    dup = fetch_records(
        "SELECT id FROM departments WHERE LOWER(department_code) = LOWER(:c) OR LOWER(department_name) = LOWER(:n)",
        {"c": code_clean, "n": name_clean},
    )
    if dup:
        return False, "A department with this code or name already exists.", None

    try:
        dept_id = db.session.execute(
            text(
                "INSERT INTO departments (department_code, department_name, description, is_active) "
                "VALUES (:c, :n, :d, TRUE) RETURNING id"
            ),
            {"c": code_clean, "n": name_clean, "d": (description or "").strip() or None},
        ).scalar()
        db.session.commit()
        return True, f"Department '{name_clean}' created successfully.", dept_id
    except Exception:
        db.session.rollback()
        raise


def update_department(dept_id, name, description=""):
    try:
        did = int(dept_id)
    except (TypeError, ValueError):
        return False, "Invalid department ID."
    name_clean = (name or "").strip()
    if not name_clean:
        return False, "Department name is required."

    dup = fetch_records(
        "SELECT id FROM departments WHERE LOWER(department_name) = LOWER(:n) AND id != :id",
        {"n": name_clean, "id": did},
    )
    if dup:
        return False, "Another department already uses this name."

    try:
        res = db.session.execute(
            text(
                "UPDATE departments SET department_name = :n, description = :d, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = :id"
            ),
            {"n": name_clean, "d": (description or "").strip() or None, "id": did},
        )
        if res.rowcount != 1:
            db.session.rollback()
            return False, "Department not found."
        db.session.commit()
        return True, "Department updated successfully."
    except Exception:
        db.session.rollback()
        raise


def toggle_department_status(dept_id):
    try:
        did = int(dept_id)
    except (TypeError, ValueError):
        return False, "Invalid department ID."
    try:
        res = db.session.execute(
            text("UPDATE departments SET is_active = NOT is_active, updated_at = CURRENT_TIMESTAMP WHERE id = :id"),
            {"id": did},
        )
        if res.rowcount != 1:
            db.session.rollback()
            return False, "Department not found."
        db.session.commit()
        return True, "Department status updated."
    except Exception:
        db.session.rollback()
        raise


def delete_department(dept_id):
    try:
        did = int(dept_id)
    except (TypeError, ValueError):
        return False, "Invalid department ID."
    linked = fetch_records("SELECT COUNT(*) FROM employees WHERE department_id = :id", {"id": did})[0][0]
    if linked > 0:
        return False, "Cannot delete department with linked employee records. Deactivate it instead."
    try:
        db.session.execute(text("DELETE FROM designations WHERE department_id = :id"), {"id": did})
        res = db.session.execute(text("DELETE FROM departments WHERE id = :id"), {"id": did})
        if res.rowcount != 1:
            db.session.rollback()
            return False, "Department not found."
        db.session.commit()
        return True, "Department deleted successfully."
    except Exception:
        db.session.rollback()
        raise


# ---------------- Designations ----------------

def get_designations(department_id="", active_only=False):
    sql = """
        SELECT des.id, des.designation_name, des.department_id, d.department_name, des.is_active
        FROM designations des
        JOIN departments d ON d.id = des.department_id
        WHERE 1=1
    """
    params = {}
    if department_id:
        try:
            params["did"] = int(department_id)
            sql += " AND des.department_id = :did"
        except (TypeError, ValueError):
            return []
    if active_only:
        sql += " AND des.is_active = TRUE AND d.is_active = TRUE"
    sql += " ORDER BY d.department_name ASC, des.designation_name ASC"
    rows = fetch_records(sql, params)
    return [
        {
            "id": r[0],
            "designation_name": r[1],
            "department_id": r[2],
            "department_name": r[3],
            "is_active": bool(r[4]),
        }
        for r in rows
    ]


def create_designation(department_id, designation_name):
    try:
        did = int(department_id)
    except (TypeError, ValueError):
        return False, "Please select a valid department.", None

    name_clean = (designation_name or "").strip()
    if not name_clean:
        return False, "Designation name is required.", None

    dept = fetch_records("SELECT id FROM departments WHERE id = :id", {"id": did})
    if not dept:
        return False, "Department not found.", None

    dup = fetch_records(
        "SELECT id FROM designations WHERE department_id = :did AND LOWER(designation_name) = LOWER(:n)",
        {"did": did, "n": name_clean},
    )
    if dup:
        return False, "This designation already exists in the selected department.", None

    try:
        desig_id = db.session.execute(
            text(
                "INSERT INTO designations (designation_name, department_id, is_active) "
                "VALUES (:n, :did, TRUE) RETURNING id"
            ),
            {"n": name_clean, "did": did},
        ).scalar()
        db.session.commit()
        return True, f"Designation '{name_clean}' created.", desig_id
    except Exception:
        db.session.rollback()
        raise


def toggle_designation_status(desig_id):
    try:
        dsid = int(desig_id)
    except (TypeError, ValueError):
        return False, "Invalid designation ID."
    try:
        res = db.session.execute(
            text("UPDATE designations SET is_active = NOT is_active, updated_at = CURRENT_TIMESTAMP WHERE id = :id"),
            {"id": dsid},
        )
        if res.rowcount != 1:
            db.session.rollback()
            return False, "Designation not found."
        db.session.commit()
        return True, "Designation status updated."
    except Exception:
        db.session.rollback()
        raise


# ---------------- Employees & RBAC ----------------

def _count_active_admins(exclude_user_id=None):
    sql = "SELECT COUNT(*) FROM users WHERE role = 'Administrator' AND COALESCE(is_active, TRUE) = TRUE"
    params = {}
    if exclude_user_id is not None:
        sql += " AND id != :uid"
        params["uid"] = int(exclude_user_id)
    return int(fetch_records(sql, params)[0][0])


def _validate_dept_and_desig(department_id, designation_id, require_active=True):
    dept_id = None
    desig_id = None
    if department_id not in (None, ""):
        try:
            dept_id = int(department_id)
        except (TypeError, ValueError):
            return False, "Invalid department selection.", None, None
        dept_rows = fetch_records("SELECT id, is_active FROM departments WHERE id = :id", {"id": dept_id})
        if not dept_rows:
            return False, "Selected department does not exist.", None, None
        if require_active and not bool(dept_rows[0][1]):
            return False, "Cannot assign an inactive department.", None, None

    if designation_id not in (None, ""):
        if dept_id is None:
            return False, "Select a department before assigning a designation.", None, None
        try:
            desig_id = int(designation_id)
        except (TypeError, ValueError):
            return False, "Invalid designation selection.", None, None
        desig_rows = fetch_records(
            "SELECT id, department_id, is_active FROM designations WHERE id = :id",
            {"id": desig_id},
        )
        if not desig_rows:
            return False, "Selected designation does not exist.", None, None
        if int(desig_rows[0][1]) != dept_id:
            return False, "Selected designation does not belong to the chosen department.", None, None
        if require_active and not bool(desig_rows[0][2]):
            return False, "Cannot assign an inactive designation.", None, None

    return True, None, dept_id, desig_id


def get_employees_paginated(
    search="",
    department_id="",
    designation_id="",
    employment_status="",
    employment_type="",
    page=1,
    per_page=10,
):
    where = "WHERE 1=1"
    params = {}
    if search and search.strip():
        params["q"] = f"%{search.strip()}%"
        where += " AND (LOWER(e.full_name) LIKE LOWER(:q) OR LOWER(e.employee_code) LIKE LOWER(:q))"
    if department_id:
        try:
            params["did"] = int(department_id)
            where += " AND e.department_id = :did"
        except (TypeError, ValueError):
            pass
    if designation_id:
        try:
            params["dsid"] = int(designation_id)
            where += " AND e.designation_id = :dsid"
        except (TypeError, ValueError):
            pass
    if employment_status in VALID_EMP_STATUSES:
        params["estatus"] = employment_status
        where += " AND e.employment_status = :estatus"
    if employment_type in VALID_EMP_TYPES:
        params["etype"] = employment_type
        where += " AND e.employment_type = :etype"

    page_sql = f"""
        SELECT
            e.id, e.user_id, e.employee_code, e.full_name,
            d.department_name, des.designation_name,
            e.employment_type, e.employment_status, u.role, u.email,
            (SELECT COUNT(*) FROM employees e {where}) AS total_count
        FROM employees e
        JOIN users u ON u.id = e.user_id
        LEFT JOIN departments d ON d.id = e.department_id
        LEFT JOIN designations des ON des.id = e.designation_id
        {where}
        ORDER BY e.id DESC
        LIMIT :lim OFFSET :off
    """
    # Optimistic single round trip: rows and total together for the requested page.
    page_num = max(int(page or 1), 1)
    rows = fetch_records(page_sql, {**params, "lim": per_page, "off": (page_num - 1) * per_page})
    if rows:
        total = int(rows[0][10])
    else:
        total = int(fetch_records(f"SELECT COUNT(*) FROM employees e {where}", params)[0][0])
    total_pages = max(math.ceil(total / per_page), 1)
    if page_num > total_pages:  # out-of-range page: clamp like before
        page_num = total_pages
        rows = fetch_records(page_sql, {**params, "lim": per_page, "off": (page_num - 1) * per_page})
    items = [
        {
            "id": r[0],
            "user_id": r[1],
            "employee_code": r[2],
            "full_name": r[3],
            "department_name": r[4] or "Unassigned",
            "designation_name": r[5] or "Unassigned",
            "employment_type": r[6],
            "employment_status": r[7],
            "status_class": r[7].lower(),
            "role": r[8],
            "email": r[9],
        }
        for r in rows
    ]
    return {
        "items": items,
        "total": total,
        "page": page_num,
        "per_page": per_page,
        "total_pages": total_pages,
    }


def get_employee_detail(emp_id):
    try:
        eid = int(emp_id)
    except (TypeError, ValueError):
        return None
    rows = fetch_records(
        """
        SELECT
            e.id, e.user_id, e.employee_code, e.full_name, e.department_id, e.designation_id,
            e.phone_number, e.joining_date, e.employment_type, e.employment_status,
            d.department_name, des.designation_name, u.email, u.role, COALESCE(u.is_active, TRUE)
        FROM employees e
        JOIN users u ON u.id = e.user_id
        LEFT JOIN departments d ON d.id = e.department_id
        LEFT JOIN designations des ON des.id = e.designation_id
        WHERE e.id = :id
        """,
        {"id": eid},
    )
    if not rows:
        return None
    r = rows[0]
    return {
        "id": r[0],
        "user_id": r[1],
        "employee_code": r[2],
        "full_name": r[3],
        "department_id": r[4],
        "designation_id": r[5],
        "phone_number": r[6] or "",
        "joining_date": str(r[7]) if r[7] else "",
        "employment_type": r[8],
        "employment_status": r[9],
        "department_name": r[10] or "Unassigned",
        "designation_name": r[11] or "Unassigned",
        "email": r[12],
        "role": r[13],
        "is_active": bool(r[14]),
    }


def get_employee_status_history(emp_id):
    rows = fetch_records(
        """
        SELECT h.previous_status, h.new_status, h.reason, h.changed_at, COALESCE(u.name, 'System')
        FROM employee_status_history h
        LEFT JOIN users u ON u.id = h.changed_by_user_id
        WHERE h.employee_id = :eid
        ORDER BY h.changed_at DESC, h.id DESC
        """,
        {"eid": int(emp_id)},
    )
    return [
        {
            "previous_status": r[0],
            "new_status": r[1],
            "reason": r[2],
            "changed_at": r[3].strftime("%Y-%m-%d %H:%M") if r[3] else "",
            "changed_by": r[4],
        }
        for r in rows
    ]


def create_employee_account(
    full_name,
    email,
    password,
    employee_code,
    role="Staff Member",
    department_id=None,
    designation_id=None,
    phone_number="",
    joining_date="",
    employment_type="Permanent",
    created_by_user_id=None,
):
    name_clean = (full_name or "").strip()
    email_clean = (email or "").strip().lower()
    code_clean = (employee_code or "").strip()
    if not name_clean or not email_clean or not code_clean:
        return False, "Full name, email, and employee code are required.", None
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email_clean):
        return False, "Please enter a valid email address.", None
    if not password or len(password) < 8:
        return False, "Password must be at least 8 characters.", None
    if role not in VALID_ROLES:
        return False, "Invalid role selected.", None
    if employment_type not in VALID_EMP_TYPES:
        return False, "Invalid employment type.", None

    ok_dd, err_dd, dept_id, desig_id = _validate_dept_and_desig(department_id, designation_id, require_active=True)
    if not ok_dd:
        return False, err_dd, None

    parsed_joining = None
    if joining_date and joining_date.strip():
        try:
            parsed_joining = date.fromisoformat(joining_date.strip()).isoformat()
        except ValueError:
            return False, "Invalid joining date format (use YYYY-MM-DD).", None

    if fetch_records("SELECT id FROM users WHERE LOWER(email) = :e", {"e": email_clean}):
        return False, "An account with this email already exists.", None
    if fetch_records(
        "SELECT id FROM employees WHERE LOWER(employee_code) = LOWER(:c)", {"c": code_clean}
    ) or fetch_records("SELECT id FROM users WHERE LOWER(employee_id) = LOWER(:c)", {"c": code_clean}):
        return False, "An employee with this employee code already exists.", None

    try:
        pw_hash = generate_password_hash(password)
        user_id = db.session.execute(
            text(
                "INSERT INTO users (name, email, password, role, employee_id, is_active) "
                "VALUES (:n, :e, :p, :r, :eid, TRUE) RETURNING id"
            ),
            {"n": name_clean, "e": email_clean, "p": pw_hash, "r": role, "eid": code_clean},
        ).scalar()

        db.session.execute(
            text("SELECT set_config('app.change_reason', 'Account created by administrator', TRUE)")
        )
        emp_id = db.session.execute(
            text(
                """
                INSERT INTO employees (
                    user_id, employee_code, full_name, department_id, designation_id,
                    phone_number, joining_date, employment_type, employment_status
                )
                VALUES (:uid, :code, :fname, :did, :dsid, :phone, :jdate, :etype, 'Active')
                RETURNING id
                """
            ),
            {
                "uid": user_id,
                "code": code_clean,
                "fname": name_clean,
                "did": dept_id,
                "dsid": desig_id,
                "phone": (phone_number or "").strip() or None,
                "jdate": parsed_joining,
                "etype": employment_type,
            },
        ).scalar()

        db.session.commit()
        return True, f"Employee '{name_clean}' created successfully.", emp_id
    except Exception:
        db.session.rollback()
        raise


def update_employee_account(
    emp_id,
    full_name,
    employee_code,
    role,
    department_id=None,
    designation_id=None,
    phone_number="",
    joining_date="",
    employment_type="Permanent",
):
    detail = get_employee_detail(emp_id)
    if not detail:
        return False, "Employee not found."

    name_clean = (full_name or "").strip()
    code_clean = (employee_code or "").strip()
    if not name_clean or not code_clean:
        return False, "Full name and employee code are required."
    if role not in VALID_ROLES:
        return False, "Invalid role selected."
    if employment_type not in VALID_EMP_TYPES:
        return False, "Invalid employment type."

    # Protect last active Administrator from role downgrade
    if detail["role"] == "Administrator" and role != "Administrator":
        if _count_active_admins(exclude_user_id=detail["user_id"]) == 0:
            return False, "Cannot remove role from the last active Administrator."

    # Require active department/designation if changing to a new one
    changing_dept = str(department_id or "") != str(detail["department_id"] or "")
    changing_desig = str(designation_id or "") != str(detail["designation_id"] or "")
    ok_dd, err_dd, dept_id, desig_id = _validate_dept_and_desig(
        department_id, designation_id, require_active=(changing_dept or changing_desig)
    )
    if not ok_dd:
        return False, err_dd

    parsed_joining = None
    if joining_date and joining_date.strip():
        try:
            parsed_joining = date.fromisoformat(joining_date.strip()).isoformat()
        except ValueError:
            return False, "Invalid joining date format (use YYYY-MM-DD)."

    dup_code = fetch_records(
        "SELECT id FROM employees WHERE LOWER(employee_code) = LOWER(:c) AND id != :eid",
        {"c": code_clean, "eid": detail["id"]},
    )
    if dup_code:
        return False, "Another employee already uses this employee code."

    try:
        db.session.execute(
            text(
                """
                UPDATE employees
                SET full_name = :fname, employee_code = :code, department_id = :did,
                    designation_id = :dsid, phone_number = :phone, joining_date = :jdate,
                    employment_type = :etype, updated_at = CURRENT_TIMESTAMP
                WHERE id = :eid
                """
            ),
            {
                "fname": name_clean,
                "code": code_clean,
                "did": dept_id,
                "dsid": desig_id,
                "phone": (phone_number or "").strip() or None,
                "jdate": parsed_joining,
                "etype": employment_type,
                "eid": detail["id"],
            },
        )
        db.session.execute(
            text("UPDATE users SET name = :fname, role = :role, employee_id = :code WHERE id = :uid"),
            {"fname": name_clean, "role": role, "code": code_clean, "uid": detail["user_id"]},
        )
        db.session.commit()
        return True, "Employee details updated successfully."
    except Exception:
        db.session.rollback()
        raise


def change_employee_status(emp_id, new_status, reason, changed_by_user_id):
    if new_status not in VALID_EMP_STATUSES:
        return False, "Invalid employment status."
    reason_clean = (reason or "").strip()
    if new_status in ("Inactive", "Suspended") and not reason_clean:
        return False, "A reason is required when suspending or deactivating an employee."
    if not reason_clean:
        reason_clean = f"Status changed to {new_status}"

    try:
        row = db.session.execute(
            text(
                "SELECT e.id, e.user_id, e.employment_status, u.role "
                "FROM employees e JOIN users u ON u.id = e.user_id "
                "WHERE e.id = :eid FOR UPDATE"
            ),
            {"eid": int(emp_id)},
        ).first()
        if not row:
            db.session.rollback()
            return False, "Employee not found."

        eid, uid, prev_status, role = row[0], row[1], row[2], row[3]
        if prev_status == new_status:
            db.session.rollback()
            return False, f"Employee is already {new_status}."

        if role == "Administrator" and new_status != "Active":
            if _count_active_admins(exclude_user_id=uid) == 0:
                db.session.rollback()
                return False, "Cannot suspend or deactivate the last active Administrator."

        if changed_by_user_id is not None:
            db.session.execute(
                text("SELECT set_config('app.actor_user_id', :uid, TRUE)"),
                {"uid": str(int(changed_by_user_id))},
            )
        db.session.execute(
            text("SELECT set_config('app.change_reason', :reason, TRUE)"),
            {"reason": reason_clean},
        )
        is_active_flag = new_status == "Active"
        db.session.execute(
            text(
                "UPDATE employees SET employment_status = :st, updated_at = CURRENT_TIMESTAMP WHERE id = :eid"
            ),
            {"st": new_status, "eid": eid},
        )
        db.session.execute(
            text("UPDATE users SET is_active = :act WHERE id = :uid"),
            {"act": is_active_flag, "uid": uid},
        )
        db.session.commit()
        return True, f"Employee status updated from {prev_status} to {new_status}."
    except Exception:
        db.session.rollback()
        raise


def get_all_users_overview():
    rows = fetch_records(
        """
        SELECT u.id, u.name, u.email, u.role, u.employee_id, COALESCE(u.is_active, TRUE),
               e.id AS emp_id, e.employment_status
        FROM users u
        LEFT JOIN employees e ON e.user_id = u.id
        ORDER BY u.id ASC
        """
    )
    return [
        {
            "user_id": r[0],
            "name": r[1],
            "email": r[2],
            "role": r[3],
            "employee_code": r[4],
            "is_active": bool(r[5]),
            "employee_id": r[6],
            "employment_status": r[7] or ("Active" if r[5] else "Inactive"),
        }
        for r in rows
    ]
