import argparse
import getpass
import re
import sys

from werkzeug.security import generate_password_hash

from app import create_app
from models import fetch_records, insert_record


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


def create_supervisor(name=None, email=None, employee_id=None):
    name = (name or "").strip() or _prompt_non_empty("Supervisor Name", "Store Supervisor")
    email = _prompt_email(email)
    employee_id = (employee_id or "").strip() or _prompt_non_empty("Employee ID", "EMP-001")
    password = _prompt_password()

    app = create_app()
    with app.app_context():
        existing = fetch_records(
            "SELECT id FROM users WHERE LOWER(email) = :email OR employee_id = :employee_id",
            {"email": email, "employee_id": employee_id},
        )
        if existing:
            print("Error: A user with this email or employee ID already exists.", file=sys.stderr)
            return 1

        password_hash = generate_password_hash(password)
        user_id = insert_record(
            "INSERT INTO users (name, email, password, role, employee_id) "
            "VALUES (:name, :email, :password, 'Store Supervisor', :employee_id) "
            "RETURNING id",
            {
                "name": name,
                "email": email,
                "password": password_hash,
                "employee_id": employee_id,
            },
        )
        print(
            f"Store Supervisor account created successfully "
            f"(id={user_id}, email={email}, employee_id={employee_id})."
        )
        return 0


def main():
    parser = argparse.ArgumentParser(
        description="Create a Store Supervisor account with an interactively entered password."
    )
    parser.add_argument("--name", help="Full name of the supervisor")
    parser.add_argument("--email", help="Email address of the supervisor")
    parser.add_argument("--employee-id", help="Unique employee ID (e.g., EMP-001)")
    args = parser.parse_args()
    sys.exit(create_supervisor(name=args.name, email=args.email, employee_id=args.employee_id))


if __name__ == "__main__":
    main()
