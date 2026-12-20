from copy import deepcopy
from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for

from controllers.auth_helpers import local_employee_access_allowed, validate_active_employee_by_code

demo_bp = Blueprint("demo", __name__, url_prefix="/demo")

SAMPLE_EMPLOYEES = [
    {"id": "demo-emp-1", "name": "Arjun Verma", "code": "DEMO-101", "department": "Production", "designation": "Line Operator", "allowance": 4, "active": True},
    {"id": "demo-emp-2", "name": "Priya Nair", "code": "DEMO-102", "department": "Maintenance", "designation": "Technician", "allowance": 3, "active": True},
    {"id": "demo-emp-3", "name": "Rohan Das", "code": "DEMO-103", "department": "Warehouse", "designation": "Store Assistant", "allowance": 4, "active": True},
    {"id": "demo-emp-4", "name": "Inactive Demo User", "code": "DEMO-104", "department": "Security", "designation": "Guard", "allowance": 0, "active": False},
]

SAMPLE_INVENTORY = [
    {"id": 1, "sku": "DEMO-SHIRT-M", "name": "Industrial Safety Shirt", "size": "M", "on_hand": 15, "reserved": 1},
    {"id": 2, "sku": "DEMO-SHIRT-L", "name": "Industrial Safety Shirt", "size": "L", "on_hand": 12, "reserved": 0},
    {"id": 3, "sku": "DEMO-SHOE-9", "name": "Steel-Toe Safety Boots", "size": "UK 9", "on_hand": 8, "reserved": 0},
]

SAMPLE_REQUESTS = [
    {
        "id": 101,
        "employee_id": "demo-emp-1",
        "employee_name": "Arjun Verma (DEMO-101)",
        "sku": "DEMO-SHIRT-M",
        "product": "Industrial Safety Shirt (Size M)",
        "qty": 1,
        "status": "Approved",
        "reserved": True,
        "pass_ref": "CP-DEMO-0101",
    },
    {
        "id": 102,
        "employee_id": "demo-emp-2",
        "employee_name": "Priya Nair (DEMO-102)",
        "sku": "DEMO-SHIRT-L",
        "product": "Industrial Safety Shirt (Size L)",
        "qty": 1,
        "status": "Pending",
        "reserved": False,
        "pass_ref": None,
    },
]


def _ensure_demo_state():
    if "demo_sandbox" not in session:
        session["demo_sandbox"] = {
            "inventory": deepcopy(SAMPLE_INVENTORY),
            "requests": deepcopy(SAMPLE_REQUESTS),
            "next_req_id": 103,
            "selected_emp_id": "demo-emp-1",
        }
        session.modified = True
    return session["demo_sandbox"]


def _guard_demo_mode():
    if not current_app.config.get("DEMO_MODE", False):
        return redirect(url_for("auth.login"))
    return None


@demo_bp.route("/supervisor")
def supervisor_dashboard():
    guard = _guard_demo_mode()
    if guard:
        return guard
    if session.get("role") == "Administrator" and session.get("user_id"):
        return redirect(url_for("supervisor.dashboard"))
    state = _ensure_demo_state()
    return render_template(
        "demo_supervisor.html",
        inventory=state["inventory"],
        requests=state["requests"],
    )


@demo_bp.route("/supervisor/action", methods=["POST"])
def supervisor_action():
    guard = _guard_demo_mode()
    if guard:
        return guard
    state = _ensure_demo_state()
    action = request.form.get("action", "")
    if action == "reset":
        session.pop("demo_sandbox", None)
        _ensure_demo_state()
        flash("Demonstration sandbox reset to initial sample data.", "success")
        return redirect(url_for("demo.supervisor_dashboard"))

    try:
        req_id = int(request.form.get("request_id", "0"))
    except ValueError:
        flash("Invalid request reference.", "error")
        return redirect(url_for("demo.supervisor_dashboard")), 400

    req_obj = next((r for r in state["requests"] if r["id"] == req_id), None)
    if not req_obj:
        flash("Demo request not found.", "error")
        return redirect(url_for("demo.supervisor_dashboard")), 404

    inv_obj = next((i for i in state["inventory"] if i["sku"] == req_obj["sku"]), None)
    if action == "approve" and req_obj["status"] == "Pending":
        if inv_obj and (inv_obj["on_hand"] - inv_obj["reserved"]) >= req_obj["qty"]:
            inv_obj["reserved"] += req_obj["qty"]
            req_obj["status"] = "Approved"
            req_obj["reserved"] = True
            req_obj["pass_ref"] = f"CP-DEMO-{req_obj['id']:04d}"
            session.modified = True
            flash(f"Demo request #{req_id} approved and stock reserved.", "success")
        else:
            flash("Insufficient available demo stock.", "error")
    elif action == "issue" and req_obj["status"] == "Approved":
        if inv_obj and inv_obj["on_hand"] >= req_obj["qty"] and inv_obj["reserved"] >= req_obj["qty"]:
            inv_obj["on_hand"] -= req_obj["qty"]
            inv_obj["reserved"] -= req_obj["qty"]
            req_obj["status"] = "Issued"
            req_obj["reserved"] = False
            session.modified = True
            flash(f"Demo request #{req_id} issued in sandbox.", "success")
    return redirect(url_for("demo.supervisor_dashboard"))


@demo_bp.route("/manager/select", methods=["GET", "POST"])
def manager_select():
    """Store Manager entry by Employee ID (no password). Same rule as Staff ID entry: only where
    local Employee ID access is enabled; elsewhere it falls back to Administrator sign-in."""
    guard = _guard_demo_mode()
    if guard:
        return guard
    if request.method == "GET" and session.get("user_id") and session.get("role") in ("Administrator", "Store Supervisor"):
        return redirect(url_for("supervisor.dashboard"))
    if not local_employee_access_allowed():
        return redirect(url_for("auth.login", role="admin", next="supervisor"))
    if request.method == "POST":
        manager = validate_active_employee_by_code(request.form.get("employee_code"), roles=("Store Supervisor",))
        if not manager:
            flash("Invalid or inactive Store Manager ID. Please check the ID and try again.", "error")
            return render_template("manager_select.html"), 400
        session.clear()  # drop any previous identity
        session["user_id"] = manager["user_id"]
        session["user_name"] = manager["full_name"]
        session["role"] = "Store Supervisor"
        session["local_employee_access"] = True
        return redirect(url_for("supervisor.dashboard"))
    return render_template("manager_select.html")


@demo_bp.route("/staff/select", methods=["GET", "POST"])
def staff_select():
    guard = _guard_demo_mode()
    if guard:
        return guard
    if session.get("role") == "Administrator" and session.get("user_id"):
        return redirect(url_for("auth.select_staff_page"))
    state = _ensure_demo_state()
    if request.method == "POST":
        raw_code = (request.form.get("employee_code") or "").strip().lower()
        if not raw_code:
            flash("Please enter an Employee ID.", "error")
            return render_template("demo_staff_select.html"), 400
        if local_employee_access_allowed():
            # Local testing mode: validate against real employee records (exact code, leading zeros kept).
            real_emp = validate_active_employee_by_code(request.form.get("employee_code"), roles=("Staff Member",))
            if not real_emp:
                flash("Invalid or inactive Employee ID. Please check the ID and try again.", "error")
                return render_template("demo_staff_select.html"), 400
            session.clear()  # drop any previous employee/admin identity
            session["user_id"] = real_emp["user_id"]
            session["user_name"] = real_emp["full_name"]
            session["role"] = "Staff Member"
            session["local_employee_access"] = True
            return redirect(url_for("staff.dashboard"))
        emp = next((e for e in SAMPLE_EMPLOYEES if e["code"].lower() == raw_code), None)
        if not emp or not emp.get("active", True):
            flash(
                "Invalid or inactive demonstration Employee ID. Sign in as Administrator to access live employee records.",
                "error",
            )
            return render_template("demo_staff_select.html"), 400
        state["selected_emp_id"] = emp["id"]
        session.modified = True
        return redirect(url_for("demo.staff_dashboard"))
    return render_template("demo_staff_select.html")


@demo_bp.route("/staff/dashboard")
def staff_dashboard():
    guard = _guard_demo_mode()
    if guard:
        return guard
    state = _ensure_demo_state()
    emp = next((e for e in SAMPLE_EMPLOYEES if e["id"] == state.get("selected_emp_id")), SAMPLE_EMPLOYEES[0])
    emp_reqs = [r for r in state["requests"] if r["employee_id"] == emp["id"]]
    return render_template(
        "demo_staff_dashboard.html",
        employee=emp,
        employees=SAMPLE_EMPLOYEES,
        inventory=state["inventory"],
        requests=emp_reqs,
    )


@demo_bp.route("/staff/request", methods=["POST"])
def staff_request():
    guard = _guard_demo_mode()
    if guard:
        return guard
    state = _ensure_demo_state()
    emp = next((e for e in SAMPLE_EMPLOYEES if e["id"] == state.get("selected_emp_id")), SAMPLE_EMPLOYEES[0])
    sku = request.form.get("sku", "")
    inv_obj = next((i for i in state["inventory"] if i["sku"] == sku), None)
    if not inv_obj or (inv_obj["on_hand"] - inv_obj["reserved"]) < 1:
        flash("Selected sample uniform is unavailable.", "error")
        return redirect(url_for("demo.staff_dashboard")), 400
    rid = state["next_req_id"]
    state["next_req_id"] += 1
    state["requests"].insert(
        0,
        {
            "id": rid,
            "employee_id": emp["id"],
            "employee_name": f"{emp['name']} ({emp['code']})",
            "sku": inv_obj["sku"],
            "product": f"{inv_obj['name']} (Size {inv_obj['size']})",
            "qty": 1,
            "status": "Pending",
            "reserved": False,
            "pass_ref": None,
        },
    )
    session.modified = True
    flash(f"Demo request #{rid} submitted for {emp['name']}. Switch to Store Manager to approve & issue.", "success")
    return redirect(url_for("demo.staff_dashboard"))
