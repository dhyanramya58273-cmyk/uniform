"""Password-free workspace entry by real Employee ID (Store Manager and Staff Member).

Allowed only where local Employee ID access is enabled (see local_employee_access_allowed);
everywhere else these pages hand over to Administrator sign-in.
"""
from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for

from controllers.auth_helpers import local_employee_access_allowed, validate_active_employee_by_code

access_bp = Blueprint("access", __name__, url_prefix="/enter")


def _admin_sign_in(next_ws):
    return redirect(url_for("auth.login", role="admin", next=next_ws))


def _enter(template, roles, role_name, dashboard_endpoint, error_message):
    manager = validate_active_employee_by_code(request.form.get("employee_code"), roles=roles)
    if not manager:
        flash(error_message, "error")
        return render_template(template), 400
    session.clear()  # drop any previous identity
    session["user_id"] = manager["user_id"]
    session["user_name"] = manager["full_name"]
    session["role"] = role_name
    session["local_employee_access"] = True
    return redirect(url_for(dashboard_endpoint))


@access_bp.route("/manager", methods=["GET", "POST"])
def manager_select():
    if not current_app.config.get("DEMO_MODE"):
        return redirect(url_for("auth.login"))
    if request.method == "GET" and session.get("user_id") and session.get("role") in ("Administrator", "Store Supervisor"):
        return redirect(url_for("supervisor.dashboard"))
    if not local_employee_access_allowed():
        return _admin_sign_in("supervisor")
    if request.method == "POST":
        if not (request.form.get("employee_code") or "").strip():
            flash("Please enter an Employee ID.", "error")
            return render_template("manager_select.html"), 400
        return _enter("manager_select.html", ("Store Supervisor",), "Store Supervisor", "supervisor.dashboard",
                      "Invalid or inactive Store Manager ID. Please check the ID and try again.")
    return render_template("manager_select.html")


@access_bp.route("/staff", methods=["GET", "POST"])
def staff_select():
    if not current_app.config.get("DEMO_MODE"):
        return redirect(url_for("auth.login"))
    if session.get("role") == "Administrator" and session.get("user_id"):
        return redirect(url_for("auth.select_staff_page"))
    if not local_employee_access_allowed():
        return _admin_sign_in("staff")
    if request.method == "POST":
        if not (request.form.get("employee_code") or "").strip():
            flash("Please enter an Employee ID.", "error")
            return render_template("staff_select.html"), 400
        return _enter("staff_select.html", ("Staff Member",), "Staff Member", "staff.dashboard",
                      "Invalid or inactive Employee ID. Please check the ID and try again.")
    return render_template("staff_select.html")
