from functools import wraps
from flask import flash, g, redirect, request, session, url_for
from sqlalchemy import text
from models import db, fetch_records


STAFF_ROLES = {"Staff Member", "Employee"}
VALID_WORKSPACES = ("Administrator", "Store Supervisor", "Employee")


def _get_live_session_account():
    """Verify session user exists and is Active in both users and employees tables."""
    user_id = session.get("user_id")
    if not user_id:
        return None, "unauthenticated"

    rows = fetch_records(
        """
        SELECT u.id, u.name, u.role, COALESCE(u.is_active, TRUE), e.employment_status
        FROM users u
        LEFT JOIN employees e ON e.user_id = u.id
        WHERE u.id = :uid
        """,
        {"uid": int(user_id)},
    )
    if not rows:
        session.clear()
        return None, "unauthenticated"

    uid, name, role, user_active, emp_status = rows[0]
    if not bool(user_active) or (emp_status is not None and emp_status != "Active"):
        session.clear()
        return None, "inactive"

    session["user_name"] = name
    session["role"] = role
    return {"id": uid, "name": name, "role": role}, "ok"


def list_active_demo_employees():
    """Return active employee accounts eligible for Employee workspace selection."""
    rows = fetch_records(
        """
        SELECT u.id, u.name, COALESCE(e.employee_code, u.employee_id) AS employee_code,
               COALESCE(e.full_name, u.name) AS full_name,
               d.department_name, des.designation_name
        FROM users u
        LEFT JOIN employees e ON e.user_id = u.id
        LEFT JOIN departments d ON d.id = e.department_id
        LEFT JOIN designations des ON des.id = e.designation_id
        WHERE COALESCE(u.is_active, TRUE) = TRUE
          AND (e.employment_status IS NULL OR e.employment_status = 'Active')
          AND u.role IN ('Staff Member', 'Employee')
        ORDER BY COALESCE(e.full_name, u.name) ASC, u.id ASC
        """
    )
    return [
        {
            "user_id": r[0],
            "name": r[1],
            "employee_code": r[2],
            "full_name": r[3],
            "department_name": r[4] or "Unassigned",
            "designation_name": r[5] or "Unassigned",
        }
        for r in rows
    ]


def validate_active_employee_user(target_user_id):
    """Validate on the server that target_user_id is an active employee user."""
    if target_user_id is None:
        return None
    try:
        uid = int(target_user_id)
    except (TypeError, ValueError):
        return None
    rows = fetch_records(
        """
        SELECT u.id, u.name, COALESCE(e.employee_code, u.employee_id) AS employee_code,
               COALESCE(e.full_name, u.name) AS full_name,
               d.department_name, des.designation_name
        FROM users u
        LEFT JOIN employees e ON e.user_id = u.id
        LEFT JOIN departments d ON d.id = e.department_id
        LEFT JOIN designations des ON des.id = e.designation_id
        WHERE u.id = :uid
          AND COALESCE(u.is_active, TRUE) = TRUE
          AND (e.employment_status IS NULL OR e.employment_status = 'Active')
          AND u.role IN ('Staff Member', 'Employee')
        """,
        {"uid": uid},
    )
    if not rows:
        return None
    r = rows[0]
    return {
        "user_id": r[0],
        "name": r[1],
        "employee_code": r[2],
        "full_name": r[3],
        "department_name": r[4] or "Unassigned",
        "designation_name": r[5] or "Unassigned",
    }


def validate_active_employee_by_code(employee_code):
    """Validate on the server that employee_code belongs to an active employee user (case-insensitive, trimmed)."""
    code = (employee_code or "").strip()
    if not code:
        return None
    rows = fetch_records(
        """
        SELECT u.id, u.name, COALESCE(e.employee_code, u.employee_id) AS employee_code,
               COALESCE(e.full_name, u.name) AS full_name,
               d.department_name, des.designation_name
        FROM users u
        LEFT JOIN employees e ON e.user_id = u.id
        LEFT JOIN departments d ON d.id = e.department_id
        LEFT JOIN designations des ON des.id = e.designation_id
        WHERE LOWER(TRIM(COALESCE(e.employee_code, u.employee_id))) = LOWER(:code)
          AND COALESCE(u.is_active, TRUE) = TRUE
          AND (e.employment_status IS NULL OR e.employment_status = 'Active')
          AND u.role IN ('Staff Member', 'Employee')
        """,
        {"code": code},
    )
    if not rows:
        return None
    r = rows[0]
    return {
        "user_id": r[0],
        "name": r[1],
        "employee_code": r[2],
        "full_name": r[3],
        "department_name": r[4] or "Unassigned",
        "designation_name": r[5] or "Unassigned",
    }


def get_effective_employee_user_id():
    """Return the active employee user_id for the current Employee workspace request."""
    return getattr(g, "acting_employee_user_id", None) or session.get("user_id")


def get_workspace_ui_context(app):
    """Build template context for the unified workspace header."""
    role = session.get("role")
    is_admin = role == "Administrator"
    eff_ws = getattr(g, "effective_workspace", None) or session.get("demo_workspace") or role or ""
    acting_emp = getattr(g, "acting_employee_record", None)
    acting_uid = getattr(g, "acting_employee_user_id", None)
    demo_employees = []
    if is_admin:
        demo_employees = list_active_demo_employees()
        if eff_ws == "Employee" and acting_emp is None:
            cand_uid = acting_uid or session.get("demo_employee_user_id")
            if cand_uid:
                acting_emp = validate_active_employee_user(cand_uid)
            if acting_emp is None and demo_employees:
                acting_emp = demo_employees[0]
            acting_uid = acting_emp["user_id"] if acting_emp else None
    return {
        "demo_mode": bool(app.config.get("DEMO_MODE", False)),
        "is_admin_session": is_admin,
        "effective_workspace": eff_ws,
        "demo_employees": demo_employees,
        "acting_employee": acting_emp,
        "acting_employee_user_id": acting_uid,
    }


def _role_redirect(role):
    if role == "Administrator":
        return redirect(url_for("admin.dashboard"))
    if role == "Store Supervisor":
        return redirect(url_for("supervisor.dashboard"))
    return redirect(url_for("staff.dashboard"))


def _sync_pg_workspace_context():
    eff_ws = getattr(g, "effective_workspace", "") or ""
    on_behalf = getattr(g, "on_behalf_of_user_id", None)
    db.session.execute(
        text(
            "SELECT set_config('app.effective_workspace', :ews, TRUE), "
            "set_config('app.on_behalf_of_user_id', :obh, TRUE)"
        ),
        {"ews": eff_ws, "obh": str(on_behalf) if on_behalf is not None else ""},
    )


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        account, state = _get_live_session_account()
        if state != "ok":
            if state == "inactive":
                flash("Your account is inactive or suspended.", "error")
            return redirect(url_for("auth.login"))
        if account["role"] != "Administrator":
            return _role_redirect(account["role"])
        g.effective_workspace = "Administrator"
        g.on_behalf_of_user_id = None
        session["demo_workspace"] = "Administrator"
        _sync_pg_workspace_context()
        return view(*args, **kwargs)
    return wrapped


def supervisor_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        account, state = _get_live_session_account()
        if state != "ok":
            if state == "inactive":
                flash("Your account is inactive or suspended.", "error")
            return redirect(url_for("auth.login"))
        if account["role"] not in ("Store Supervisor", "Administrator"):
            return _role_redirect(account["role"])
        g.effective_workspace = "Store Supervisor"
        g.on_behalf_of_user_id = None
        if account["role"] == "Administrator":
            session["demo_workspace"] = "Store Supervisor"
        _sync_pg_workspace_context()
        return view(*args, **kwargs)
    return wrapped


def staff_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        account, state = _get_live_session_account()
        if state != "ok":
            if state == "inactive":
                flash("Your account is inactive or suspended.", "error")
            return redirect(url_for("auth.login"))

        if account["role"] in STAFF_ROLES:
            g.effective_workspace = "Employee"
            g.acting_employee_user_id = account["id"]
            g.on_behalf_of_user_id = None
            _sync_pg_workspace_context()
            return view(*args, **kwargs)

        if account["role"] == "Administrator":
            g.effective_workspace = "Employee"
            session["demo_workspace"] = "Employee"
            explicit_emp = request.form.get("acting_employee_id") or request.args.get("emp_uid")
            if explicit_emp is not None and str(explicit_emp).strip() != "":
                emp = validate_active_employee_user(explicit_emp)
                if not emp:
                    flash("Selected employee is invalid or inactive.", "error")
                    return redirect(url_for("staff.dashboard"))
            else:
                sess_emp = session.get("demo_employee_user_id")
                emp = validate_active_employee_user(sess_emp) if sess_emp else None
                if emp is None:
                    employees = list_active_demo_employees()
                    emp = employees[0] if employees else None
            if emp is None:
                flash("No active employee account is available. Create an active employee first.", "error")
                return redirect(url_for("admin.employees"))

            session["demo_employee_user_id"] = emp["user_id"]
            g.acting_employee_user_id = emp["user_id"]
            g.acting_employee_record = emp
            g.on_behalf_of_user_id = emp["user_id"]
            _sync_pg_workspace_context()
            return view(*args, **kwargs)

        return _role_redirect(account["role"])
    return wrapped
