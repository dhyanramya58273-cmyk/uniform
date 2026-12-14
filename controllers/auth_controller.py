from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from werkzeug.security import generate_password_hash
from models import db, fetch_records, insert_record
from models.user_model import validate_registration_form, authenticate_user

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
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
            "SELECT id FROM users WHERE LOWER(email) = :email OR employee_id = :employee_id",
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
        insert_record(
            "INSERT INTO users (name, email, password, role, employee_id) "
            "VALUES (:name, :email, :password, 'Staff Member', :employee_id) "
            "RETURNING id",
            {
                "name": name,
                "email": email,
                "password": password_hash,
                "employee_id": employee_id,
            },
        )
    except Exception:
        flash("Unable to connect to the database. Please try again.", "error")
        return render_template("register.html"), 503

    flash("Registration successful. Please <strong>login</strong> to continue.", "success")
    return render_template("register.html"), 200


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html")

    email = (request.form.get("email") or "").strip().lower()
    password = request.form.get("password") or ""
    if not email or not password:
        flash("Email and password are required.", "error")
        return render_template("login.html")

    try:
        user = authenticate_user(email, password)
    except Exception:
        flash("Invalid email or password.", "error")
        return render_template("login.html")

    if not user:
        flash("Invalid email or password.", "error")
        return render_template("login.html")

    session["user_id"] = user["id"]
    session["user_name"] = user["name"]
    session["role"] = user["role"]
    if user["role"] == "Store Supervisor":
        return redirect(url_for("supervisor.dashboard"))
    return redirect(url_for("staff.dashboard"))


@auth_bp.route("/logout")
def logout():
    session.clear()
    session.modified = True
    return redirect(url_for("auth.login"))
