import argparse
import getpass
import re
import sys

from sqlalchemy import text
from werkzeug.security import generate_password_hash

from app import create_app
from models import db, fetch_records


def _prompt_non_empty(label, default=None):
    prompt = f"{label} [{default}]: " if default else f"{label}: "
    while True:
        value = input(prompt).strip()
        if not value and default:
            return default
        if value:
            return value
        print(f"{label} cannot be empty.")


def _prompt_email(initial=None):
    email = (initial or "").strip().lower()
    while True:
        if not email:
            email = input("Email address: ").strip().lower()
        if re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
            return email
        print("Please enter a valid email address.")
        email = ""


def _prompt_password():
    while True:
        password = getpass.getpass("Password (min 8 characters): ")
        if len(password) < 8:
            print("Password must be at least 8 characters.")
            continue
        confirm = getpass.getpass("Confirm password: ")
        if password != confirm:
            print("Passwords do not match. Please try again.")
            continue
        return password


def create_admin(name=None, email=None, employee_id=None):
    name = (name or "").strip() or _prompt_non_empty("Administrator Name", "System Administrator")
    email = _prompt_email(email)
    employee_id = (employee_id or "").strip() or _prompt_non_empty("Employee Code", "ADM-001")
    password = _prompt_password()

    app = create_app()
    with app.app_context():
        existing = fetch_records(
            "SELECT id FROM users WHERE LOWER(email) = :email OR LOWER(employee_id) = LOWER(:eid)",
            {"email": email, "eid": employee_id},
        )
        if existing:
            print("Error: A user with this email or employee code already exists.", file=sys.stderr)
            return 1

        password_hash = generate_password_hash(password)
        try:
            user_id = db.session.execute(
                text(
                    "INSERT INTO users (name, email, password, role, employee_id, is_active) "
                    "VALUES (:name, :email, :password, 'Administrator', :eid, TRUE) "
                    "RETURNING id"
                ),
                {
                    "name": name,
                    "email": email,
                    "password": password_hash,
                    "eid": employee_id,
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
            raise

        print(
            f"Administrator account created successfully "
            f"(id={user_id}, email={email}, employee_code={employee_id})."
        )
        return 0


def main():
    parser = argparse.ArgumentParser(
        description="Bootstrap an Administrator account with an interactively entered password."
    )
    parser.add_argument("--name", help="Full name of the administrator")
    parser.add_argument("--email", help="Email address of the administrator")
    parser.add_argument("--employee-id", help="Unique employee code (e.g., ADM-001)")
    args = parser.parse_args()
    sys.exit(create_admin(name=args.name, email=args.email, employee_id=args.employee_id))


if __name__ == "__main__":
    main()
