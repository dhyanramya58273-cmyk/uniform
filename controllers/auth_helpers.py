import os
from functools import wraps
from flask import current_app, flash, g, redirect, request, session, url_for
from sqlalchemy import text
from models import db, fetch_records


STAFF_ROLES = {"Staff Member", "Employee"}
VALID_WORKSPACES = ("Administrator", "Store Supervisor", "Employee")


LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def local_employee_access_allowed():
    """Passwordless real-employee entry: only when explicitly enabled, in demo mode, on a loopback
    request, and never on Render. Production keeps password/admin-only access."""
    app = current_app
    if not app.config.get("LOCAL_EMPLOYEE_ID_ACCESS") or not app.config.get("DEMO_MODE"):
        return False
    if os.getenv("RENDER"):
        return False
    host = (request.host or "").rsplit(":", 1)[0].strip("[]").lower()
    return host in LOOPBACK_HOSTS and (request.remote_addr or "") in LOOPBACK_HOSTS


def _get_live_session_account():
    """Verify session user exists and is Active in both users and employees tables."""
    user_id = session.get("user_id")
    if not user_id:
        return None, "unauthenticated"
    if session.get("local_employee_access") and not local_employee_access_allowed():
        session.clear()
        return None, "unauthenticated"

    cached = g.get("_live_account")
    if cached is not None and cached[0] == user_id:
        return cached[1], "ok"

    params = {"uid": int(user_id)}
    ctx_cols = ""
    if not db.session().in_transaction():
        # First statement of the transaction: apply the actor/workspace context in this same round
        # trip and tell the after_begin hook to skip its separate set_config call.
        eff_ws = getattr(g, "effective_workspace", "") or ""
        on_behalf = getattr(g, "on_behalf_of_user_id", None)
        obh = str(on_behalf) if on_behalf is not None else ""
        params.update({"actor": str(user_id), "cid": getattr(g, "correlation_id", "") or "", "ews": eff_ws, "obh": obh})
        ctx_cols = (
            ", set_config('app.actor_user_id', :actor, TRUE)"
            ", set_config('app.correlation_id', :cid, TRUE)"
            ", set_config('app.effective_workspace', :ews, TRUE)"
            ", set_config('app.on_behalf_of_user_id', :obh, TRUE)"
        )
        g._skip_after_begin_once = True
        g._pg_ws_ctx = (eff_ws, obh)

    # Unread notification count rides along (header badge, recomputed every request). It is run via
    # query_to_xml so databases without the notifications table still authenticate normally.
    rows = fetch_records(
        f"""
        SELECT u.id, u.name, u.role, COALESCE(u.is_active, TRUE), e.employment_status,
               CASE WHEN to_regclass('public.notifications') IS NULL THEN 0
                    ELSE (xpath('/row/c/text()', query_to_xml(
                        format('SELECT COUNT(*) AS c FROM notifications WHERE recipient_user_id = %s AND read_at IS NULL', u.id),
                        FALSE, TRUE, '')))[1]::text::int
               END AS unread
               {ctx_cols}
        FROM users u
        LEFT JOIN employees e ON e.user_id = u.id
        WHERE u.id = :uid
        """,
        params,
    )
    if not rows:
        session.clear()
        return None, "unauthenticated"

    uid, name, role, user_active, emp_status, unread = rows[0][:6]
    g._unread_notifications = (uid, int(unread or 0))
    if not bool(user_active) or (emp_status is not None and emp_status != "Active"):
        session.clear()
        return None, "inactive"

    session["user_name"] = name
    session["role"] = role
    account = {"id": uid, "name": name, "role": role}
    g._live_account = (user_id, account)  # reuse within this request only
    return account, "ok"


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


def validate_active_employee_by_code(employee_code, roles=("Staff Member", "Employee")):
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
        WHERE LOWER(COALESCE(NULLIF(TRIM(e.employee_code), ''), TRIM(u.employee_id))) = LOWER(:code)
          AND COALESCE(u.is_active, TRUE) = TRUE
          AND (e.employment_status IS NULL OR e.employment_status = 'Active')
          AND u.role = ANY(:roles)
        """,
        {"code": code, "roles": list(roles)},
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
    # Employee list is no longer rendered (no dropdown); avoid a full-table query on every admin page.
    demo_employees = []
    if is_admin:
        if eff_ws == "Employee" and acting_emp is None:
            cand_uid = acting_uid or session.get("demo_employee_user_id")
            if cand_uid:
                acting_emp = validate_active_employee_user(cand_uid)
            acting_uid = acting_emp["user_id"] if acting_emp else None
    return {
        "demo_mode": bool(app.config.get("DEMO_MODE", False)),
        "local_employee_session": bool(session.get("local_employee_access")),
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
    obh = str(on_behalf) if on_behalf is not None else ""
    # Skip the round trip when the current transaction's after_begin hook already applied these values.
    if db.session().in_transaction() and g.get("_pg_ws_ctx") == (eff_ws, obh):
        return
    db.session.execute(
        text(
            "SELECT set_config('app.effective_workspace', :ews, TRUE), "
            "set_config('app.on_behalf_of_user_id', :obh, TRUE)"
        ),
        {"ews": eff_ws, "obh": obh},
    )
    g._pg_ws_ctx = (eff_ws, obh)


def _preseed_workspace(ws):
    """Set workspace before the first query so the after_begin hook applies it in the same round trip."""
    g.effective_workspace = ws
    g.on_behalf_of_user_id = None


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        _preseed_workspace("Administrator")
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
        _preseed_workspace("Store Supervisor")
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
        _preseed_workspace("Employee")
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
                return redirect(url_for("auth.select_staff_page"))

            session["demo_employee_user_id"] = emp["user_id"]
            g.acting_employee_user_id = emp["user_id"]
            g.acting_employee_record = emp
            g.on_behalf_of_user_id = emp["user_id"]
            _sync_pg_workspace_context()
            return view(*args, **kwargs)

        return _role_redirect(account["role"])
    return wrapped
