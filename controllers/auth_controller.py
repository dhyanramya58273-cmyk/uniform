from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from sqlalchemy import text
from werkzeug.security import generate_password_hash

from controllers.auth_helpers import (
    VALID_WORKSPACES,
    admin_required,
    validate_active_employee_by_code,
    validate_active_employee_user,
)
from models import db, fetch_records
from models.user_model import authenticate_user, validate_registration_form

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_app.config.get("DEMO_MODE"):
        flash("Self-registration is turned off. Please ask your administrator to create your account.", "error")
        return render_template("login.html"), 403
    if request.method == "GET":
        return render_template("register.html")

    errors = validate_registration_form(request.form)
    if errors:
        for message in errors:
            flash(message, "error")
        return render_template("register.html"), 400

    name = request.form["name"].strip()
    email = request.form["email"].strip().lower()
    password = request.form["password"]
    employee_id = request.form["employee_id"].strip()

    try:
        duplicates = fetch_records(
            """
            SELECT u.id FROM users u
            WHERE LOWER(u.email) = :email OR LOWER(u.employee_id) = LOWER(:employee_id)
            UNION ALL
            SELECT e.id FROM employees e
            WHERE LOWER(e.employee_code) = LOWER(:employee_id)
            """,
            {"email": email, "employee_id": employee_id},
        )
    except Exception:
        db.session.rollback()
        flash("Unable to connect to the database. Please try again.", "error")
        return render_template("register.html"), 503

    if duplicates:
        flash("An account with this email or employee ID already exists.", "error")
        return render_template("register.html"), 409

    try:
        password_hash = generate_password_hash(password)
        user_id = db.session.execute(
            text(
                "INSERT INTO users (name, email, password, role, employee_id, is_active) "
                "VALUES (:name, :email, :password, 'Staff Member', :employee_id, TRUE) "
                "RETURNING id"
            ),
            {
                "name": name,
                "email": email,
                "password": password_hash,
                "employee_id": employee_id,
            },
        ).scalar()

        db.session.execute(
            text(
                "INSERT INTO employees (user_id, employee_code, full_name, employment_type, employment_status) "
                "VALUES (:uid, :ecode, :fname, 'Permanent', 'Active')"
            ),
            {"uid": user_id, "ecode": employee_id, "fname": name},
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        flash("Unable to connect to the database. Please try again.", "error")
        return render_template("register.html"), 503

    flash("Registration successful. Please <strong>login</strong> to continue.", "success")
    return render_template("register.html"), 200


@auth_bp.route("/workspaces")
def workspaces():
    if not current_app.config.get("DEMO_MODE"):
        return redirect(url_for("auth.login"))
    return render_template("workspace_select.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    demo_mode = bool(current_app.config.get("DEMO_MODE"))
    next_ws = (request.values.get("next_ws") or request.values.get("next") or "admin").strip().lower()
    if next_ws not in ("admin", "supervisor", "staff"):
        next_ws = "admin"

    if request.method == "GET":
        if demo_mode and request.args.get("role") != "admin":
            return render_template("workspace_select.html")
        if demo_mode and session.get("role") == "Administrator":
            if next_ws == "supervisor":
                return redirect(url_for("supervisor.dashboard"))
            if next_ws == "staff":
                return redirect(url_for("auth.select_staff_page"))
            return redirect(url_for("admin.dashboard"))
        return render_template("login.html", next_ws=next_ws)

    email = (request.form.get("email") or "").strip().lower()
    password = request.form.get("password") or ""
    if not email or not password:
        flash("Email and password are required.", "error")
        return render_template("login.html", next_ws=next_ws)

    try:
        user, auth_status = authenticate_user(email, password)
    except Exception:
        flash("Invalid email or password.", "error")
        return render_template("login.html", next_ws=next_ws)

    if auth_status == "inactive":
        flash("Your account is inactive or suspended. Please contact your administrator.", "error")
        return render_template("login.html", next_ws=next_ws), 403

    if not user:
        flash("Invalid email or password.", "error")
        return render_template("login.html", next_ws=next_ws)

    if demo_mode and user["role"] != "Administrator":
        flash(
            "Staff and Store Manager accounts can't sign in here. "
            "Please sign in with an administrator account.",
            "error",
        )
        return render_template("login.html", next_ws=next_ws), 403

    session["user_id"] = user["id"]
    session["user_name"] = user["name"]
    session["role"] = user["role"]
    if user["role"] == "Administrator":
        session["demo_workspace"] = "Administrator"
        if demo_mode and next_ws == "supervisor":
            session["demo_workspace"] = "Store Supervisor"
            return redirect(url_for("supervisor.dashboard"))
        if demo_mode and next_ws == "staff":
            session["demo_workspace"] = "Employee"
            return redirect(url_for("auth.select_staff_page"))
        return redirect(url_for("admin.dashboard"))
    if user["role"] == "Store Supervisor":
        return redirect(url_for("supervisor.dashboard"))
    return redirect(url_for("staff.dashboard"))


@auth_bp.route("/workspace/select-staff")
@admin_required
def select_staff_page():
    return render_template("workspace_select_staff.html")


@auth_bp.route("/workspace/switch", methods=["POST"])
@admin_required
def switch_workspace():
    workspace = (request.form.get("workspace") or "").strip()
    if workspace not in VALID_WORKSPACES:
        flash("Invalid workspace selection.", "error")
        return redirect(url_for("admin.dashboard")), 400

    session["demo_workspace"] = workspace
    if workspace == "Administrator":
        return redirect(url_for("admin.dashboard"))
    if workspace == "Store Supervisor":
        return redirect(url_for("supervisor.dashboard"))
    emp_uid = request.form.get("employee_user_id")
    if emp_uid:
        emp = validate_active_employee_user(emp_uid)
        if not emp:
            flash("Selected employee is invalid or inactive.", "error")
            return redirect(url_for("admin.dashboard")), 400
        session["demo_employee_user_id"] = emp["user_id"]
        return redirect(url_for("staff.dashboard", emp_uid=emp["user_id"]))
    session.pop("demo_employee_user_id", None)
    return redirect(url_for("auth.select_staff_page"))


@admin_required
def _admin_change_employee():
    session.pop("demo_employee_user_id", None)
    session["demo_workspace"] = "Employee"
    return redirect(url_for("auth.select_staff_page"))


@auth_bp.route("/workspace/change-employee")
def change_employee():
    if session.get("local_employee_access"):
        session.clear()  # local Employee ID session: forget the previous employee entirely
        return redirect(url_for("demo.staff_select"))
    return _admin_change_employee()


@auth_bp.route("/workspace/select-employee", methods=["POST"])
@admin_required
def select_demo_employee():
    emp_code = request.form.get("employee_code")
    emp_uid = request.form.get("employee_user_id")
    if emp_code is not None:
        emp = validate_active_employee_by_code(emp_code)
        if not emp:
            flash("Invalid or inactive Employee ID. Please check the ID and try again.", "error")
            return render_template("workspace_select_staff.html"), 400
    else:
        emp = validate_active_employee_user(emp_uid)
        if not emp:
            flash("Selected employee is invalid or inactive.", "error")
            return redirect(url_for("staff.dashboard")), 400

    session["demo_employee_user_id"] = emp["user_id"]
    session["demo_workspace"] = "Employee"

    next_url = (request.form.get("next_url") or "").strip()
    if next_url.startswith("/staff/"):
        base = next_url.split("?")[0]
        return redirect(f"{base}?emp_uid={emp['user_id']}")
    return redirect(url_for("staff.dashboard", emp_uid=emp["user_id"]))


@auth_bp.route("/logout")
def logout():
    session.clear()
    session.modified = True
    return redirect(url_for("auth.login"))
