from datetime import date
from sqlalchemy import text
from models import db, fetch_records


def get_policies(active_only=False):
    sql = """
        SELECT
            p.id, p.policy_name, p.category_id, c.name AS category_name,
            p.maximum_quantity, p.renewal_period_months, p.unit_of_measure,
            p.effective_from, p.effective_until, p.is_active
        FROM uniform_policies p
        JOIN categories c ON c.id = p.category_id
        WHERE 1=1
    """
    if active_only:
        sql += " AND p.is_active = TRUE"
    sql += " ORDER BY p.effective_from DESC, p.id DESC"
    rows = fetch_records(sql)
    return [
        {
            "id": r[0],
            "policy_name": r[1],
            "category_id": r[2],
            "category_name": r[3],
            "maximum_quantity": int(r[4]),
            "renewal_period_months": int(r[5]),
            "unit_of_measure": r[6],
            "effective_from": str(r[7]),
            "effective_until": str(r[8]) if r[8] else "",
            "is_active": bool(r[9]),
        }
        for r in rows
    ]


def get_policy_by_id(policy_id):
    try:
        pid = int(policy_id)
    except (TypeError, ValueError):
        return None
    rows = fetch_records(
        """
        SELECT
            p.id, p.policy_name, p.category_id, c.name AS category_name,
            p.maximum_quantity, p.renewal_period_months, p.unit_of_measure,
            p.effective_from, p.effective_until, p.is_active
        FROM uniform_policies p
        JOIN categories c ON c.id = p.category_id
        WHERE p.id = :id
        """,
        {"id": pid},
    )
    if not rows:
        return None
    r = rows[0]
    return {
        "id": r[0],
        "policy_name": r[1],
        "category_id": r[2],
        "category_name": r[3],
        "maximum_quantity": int(r[4]),
        "renewal_period_months": int(r[5]),
        "unit_of_measure": r[6],
        "effective_from": r[7],
        "effective_until": r[8],
        "is_active": bool(r[9]),
    }


def create_policy(
    policy_name,
    category_id,
    maximum_quantity,
    renewal_period_months,
    unit_of_measure="Pieces",
    effective_from="",
    effective_until="",
    created_by=None,
):
    name_clean = (policy_name or "").strip()
    if not name_clean:
        return False, "Policy name is required.", None
    try:
        cid = int(category_id)
        max_qty = int(maximum_quantity)
        months = int(renewal_period_months)
    except (TypeError, ValueError):
        return False, "Category, maximum quantity, and renewal months must be valid numbers.", None

    if max_qty <= 0:
        return False, "Maximum quantity must be greater than 0.", None
    if months <= 0:
        return False, "Renewal period must be at least 1 month.", None

    if not fetch_records("SELECT id FROM categories WHERE id = :id AND active = TRUE", {"id": cid}):
        return False, "Selected category does not exist or is inactive.", None

    try:
        eff_from = date.fromisoformat((effective_from or "").strip() or date.today().isoformat())
    except ValueError:
        return False, "Invalid effective_from date (use YYYY-MM-DD).", None

    eff_until = None
    if effective_until and effective_until.strip():
        try:
            eff_until = date.fromisoformat(effective_until.strip())
        except ValueError:
            return False, "Invalid effective_until date (use YYYY-MM-DD).", None
        if eff_until < eff_from:
            return False, "Effective until date cannot be earlier than effective from date.", None

    uom = (unit_of_measure or "Pieces").strip()[:30] or "Pieces"

    try:
        pid = db.session.execute(
            text(
                """
                INSERT INTO uniform_policies (
                    policy_name, category_id, maximum_quantity, renewal_period_months,
                    unit_of_measure, effective_from, effective_until, is_active, created_by
                )
                VALUES (:name, :cid, :qty, :months, :uom, :efrom, :euntil, TRUE, :uid)
                RETURNING id
                """
            ),
            {
                "name": name_clean,
                "cid": cid,
                "qty": max_qty,
                "months": months,
                "uom": uom,
                "efrom": eff_from.isoformat(),
                "euntil": eff_until.isoformat() if eff_until else None,
                "uid": created_by,
            },
        ).scalar()
        db.session.commit()
        return True, f"Policy '{name_clean}' created successfully.", pid
    except Exception:
        db.session.rollback()
        raise


def toggle_policy_status(policy_id):
    try:
        pid = int(policy_id)
    except (TypeError, ValueError):
        return False, "Invalid policy ID."
    try:
        res = db.session.execute(
            text("UPDATE uniform_policies SET is_active = NOT is_active, updated_at = CURRENT_TIMESTAMP WHERE id = :id"),
            {"id": pid},
        )
        if res.rowcount != 1:
            db.session.rollback()
            return False, "Policy not found."
        db.session.commit()
        return True, "Policy status updated."
    except Exception:
        db.session.rollback()
        raise


def get_eligibility_rules():
    rows = fetch_records(
        """
        SELECT
            e.id, e.department_id, d.department_name,
            e.policy_id, p.policy_name, c.name AS category_name,
            e.designation_id, des.designation_name,
            e.product_id, pr.product_name,
            e.is_eligible
        FROM department_uniform_eligibility e
        JOIN departments d ON d.id = e.department_id
        JOIN uniform_policies p ON p.id = e.policy_id
        JOIN categories c ON c.id = p.category_id
        LEFT JOIN designations des ON des.id = e.designation_id
        LEFT JOIN uniform_products pr ON pr.id = e.product_id
        ORDER BY d.department_name ASC, des.designation_name ASC NULLS FIRST, p.policy_name ASC
        """
    )
    return [
        {
            "id": r[0],
            "department_id": r[1],
            "department_name": r[2],
            "policy_id": r[3],
            "policy_name": r[4],
            "category_name": r[5],
            "designation_id": r[6],
            "designation_name": r[7] or "All Designations",
            "product_id": r[8],
            "product_name": r[9] or "All Category Products",
            "is_eligible": bool(r[10]),
        }
        for r in rows
    ]


def assign_eligibility_rule(
    department_id,
    policy_id,
    designation_id=None,
    product_id=None,
    is_eligible=True,
):
    try:
        did = int(department_id)
        pid = int(policy_id)
    except (TypeError, ValueError):
        return False, "Valid department and policy are required.", None

    dept = fetch_records("SELECT id, is_active FROM departments WHERE id = :id", {"id": did})
    if not dept or not bool(dept[0][1]):
        return False, "Selected department does not exist or is inactive.", None

    policy = get_policy_by_id(pid)
    if not policy:
        return False, "Selected policy not found.", None

    desig_id = None
    if designation_id not in (None, ""):
        try:
            desig_id = int(designation_id)
        except (TypeError, ValueError):
            return False, "Invalid designation.", None
        desig = fetch_records(
            "SELECT id, department_id, is_active FROM designations WHERE id = :id",
            {"id": desig_id},
        )
        if not desig or int(desig[0][1]) != did or not bool(desig[0][2]):
            return False, "Designation does not belong to the selected department or is inactive.", None

    prod_id = None
    if product_id not in (None, ""):
        try:
            prod_id = int(product_id)
        except (TypeError, ValueError):
            return False, "Invalid product.", None
        prod = fetch_records("SELECT id, category_id FROM uniform_products WHERE id = :id", {"id": prod_id})
        if not prod:
            return False, "Selected product not found.", None
        if int(prod[0][1]) != int(policy["category_id"]):
            return False, "Selected product belongs to a different category than the policy.", None

    dup = fetch_records(
        """
        SELECT id FROM department_uniform_eligibility
        WHERE department_id = :did AND policy_id = :pid
          AND COALESCE(designation_id, 0) = :dsid
          AND COALESCE(product_id, 0) = :prid
        """,
        {"did": did, "pid": pid, "dsid": desig_id or 0, "prid": prod_id or 0},
    )
    if dup:
        return False, "An identical eligibility rule already exists.", None

    try:
        rule_id = db.session.execute(
            text(
                """
                INSERT INTO department_uniform_eligibility (
                    department_id, policy_id, designation_id, product_id, is_eligible
                )
                VALUES (:did, :pid, :dsid, :prid, :elig)
                RETURNING id
                """
            ),
            {
                "did": did,
                "pid": pid,
                "dsid": desig_id,
                "prid": prod_id,
                "elig": bool(is_eligible),
            },
        ).scalar()
        db.session.commit()
        return True, "Eligibility rule assigned successfully.", rule_id
    except Exception:
        db.session.rollback()
        raise


def preview_affected_employees(department_id, designation_id=None):
    try:
        did = int(department_id)
    except (TypeError, ValueError):
        return {"count": 0, "employees": []}
    sql = """
        SELECT e.employee_code, e.full_name
        FROM employees e
        WHERE e.department_id = :did AND e.employment_status = 'Active'
    """
    params = {"did": did}
    if designation_id not in (None, ""):
        try:
            params["dsid"] = int(designation_id)
            sql += " AND e.designation_id = :dsid"
        except (TypeError, ValueError):
            pass
    sql += " ORDER BY e.full_name ASC"
    rows = fetch_records(sql, params)
    return {
        "count": len(rows),
        "employees": [{"employee_code": r[0], "full_name": r[1]} for r in rows[:20]],
    }


def resolve_employee_eligibility(user_id, product_id, category_id, as_of_date=None):
    """Deterministic eligibility resolution: designation+product > designation+category > dept+product > dept+category."""
    check_date = as_of_date or date.today()
    emp_rows = fetch_records(
        """
        SELECT e.id, e.department_id, e.designation_id, e.employment_status, d.is_active
        FROM employees e
        LEFT JOIN departments d ON d.id = e.department_id
        WHERE e.user_id = :uid
        """,
        {"uid": int(user_id)},
    )
    if not emp_rows:
        return {
            "eligible": False,
            "reason": "Employee profile is missing. Contact your Administrator.",
            "employee_id": None,
            "policy": None,
        }

    emp_id, dept_id, desig_id, emp_status, dept_active = emp_rows[0]
    if emp_status != "Active":
        return {
            "eligible": False,
            "reason": f"Employee account is {emp_status}.",
            "employee_id": emp_id,
            "policy": None,
        }
    if dept_id is None:
        return {
            "eligible": False,
            "reason": "Your employee profile has no department assigned. Contact your Administrator to assign a department.",
            "employee_id": emp_id,
            "policy": None,
        }
    if not bool(dept_active):
        return {
            "eligible": False,
            "reason": "Your assigned department is currently inactive.",
            "employee_id": emp_id,
            "policy": None,
        }

    rules = fetch_records(
        """
        SELECT
            e.id, e.is_eligible,
            p.id, p.policy_name, p.category_id, p.maximum_quantity,
            p.renewal_period_months, p.unit_of_measure, p.effective_from, p.effective_until,
            CASE
                WHEN e.designation_id IS NOT NULL AND e.product_id IS NOT NULL THEN 1
                WHEN e.designation_id IS NOT NULL AND e.product_id IS NULL THEN 2
                WHEN e.designation_id IS NULL AND e.product_id IS NOT NULL THEN 3
                ELSE 4
            END AS specificity
        FROM department_uniform_eligibility e
        JOIN uniform_policies p ON p.id = e.policy_id
        WHERE e.department_id = :did
          AND p.category_id = :cid
          AND p.is_active = TRUE
          AND p.effective_from <= :as_of
          AND (p.effective_until IS NULL OR p.effective_until >= :as_of)
          AND (e.designation_id IS NULL OR e.designation_id = :dsid)
          AND (e.product_id IS NULL OR e.product_id = :pid)
        ORDER BY specificity ASC, p.effective_from DESC, p.id DESC
        LIMIT 1
        """,
        {
            "did": int(dept_id),
            "cid": int(category_id),
            "as_of": check_date.isoformat(),
            "dsid": desig_id,
            "pid": int(product_id),
        },
    )
    if not rules:
        return {
            "eligible": False,
            "reason": "No active uniform eligibility policy covers this category for your department/designation.",
            "employee_id": emp_id,
            "policy": None,
        }

    r = rules[0]
    if not bool(r[1]):
        return {
            "eligible": False,
            "reason": "Your department or designation is marked ineligible for this uniform.",
            "employee_id": emp_id,
            "policy": None,
        }

    policy = {
        "id": r[2],
        "policy_name": r[3],
        "category_id": r[4],
        "maximum_quantity": int(r[5]),
        "renewal_period_months": int(r[6]),
        "unit_of_measure": r[7],
        "effective_from": r[8],
        "effective_until": r[9],
    }
    return {
        "eligible": True,
        "reason": "Eligible",
        "employee_id": emp_id,
        "policy": policy,
    }
