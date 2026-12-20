import os
import pathlib
import re
import sys
import pytest
from sqlalchemy import create_engine, text, URL
from werkzeug.security import generate_password_hash

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ["DATABASE_URL"] = ""
os.environ["POSTGRES_DB"] = "uniform_distribution_test"

from app import create_app  # noqa: E402
from models import fetch_records  # noqa: E402
from models.catalog_model import create_product_with_variants  # noqa: E402
from models.profile_model import get_employee_size_profiles, save_employee_size_preference  # noqa: E402


SCHEMA_SQL = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
MIGRATION1_SQL = (ROOT / "database" / "migrations" / "001_phase1_catalog_variants_inventory.sql").read_text(encoding="utf-8")
MIGRATION2_SQL = (ROOT / "database" / "migrations" / "002_phase2_employee_management.sql").read_text(encoding="utf-8")
MIGRATION3_SQL = (ROOT / "database" / "migrations" / "003_phase3_uniform_eligibility.sql").read_text(encoding="utf-8")
MIGRATION4_SQL = (ROOT / "database" / "migrations" / "004_phase4_active_database.sql").read_text(encoding="utf-8")
MIGRATION5_SQL = (ROOT / "database" / "migrations" / "005_phase5_stock_reservation.sql").read_text(encoding="utf-8")
ROLLBACK2_SQL = (ROOT / "database" / "migrations" / "002_phase2_rollback.sql").read_text(encoding="utf-8")


def _test_engine():
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    url = URL.create(
        drivername="postgresql+psycopg",
        username=os.getenv("POSTGRES_USER", "postgres"),
        password=os.getenv("POSTGRES_PASSWORD", ""),
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5001")),
        database="uniform_distribution_test",
    )
    return create_engine(url)


def _csrf(client, path="/login"):
    r = client.get(path)
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', r.get_data(as_text=True))
    assert m, f"CSRF token not found on {path}"
    return m.group(1)


def _login(client, email, password):
    token = _csrf(client, "/login")
    return client.post(
        "/login",
        data={"csrf_token": token, "email": email, "password": password},
        follow_redirects=False,
    )


@pytest.fixture(scope="module")
def app():
    eng = _test_engine()
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        conn.execute(text(SCHEMA_SQL))
        # Seed legacy users, uniform, and request before Phase 1 & Phase 2 migrations
        conn.execute(text("""
            INSERT INTO users (name, email, password, role, employee_id) VALUES
            ('Legacy Supervisor', 'sup@test.local', :sup_pw, 'Store Supervisor', 'EMP-SUP-1'),
            ('Legacy Staff', 'staff@test.local', :stf_pw, 'Staff Member', 'EMP-STF-1')
        """), {
            "sup_pw": generate_password_hash("SupervisorPass1!"),
            "stf_pw": generate_password_hash("StaffPass1!"),
        })
        conn.execute(text("""
            INSERT INTO uniforms (uniform_name, size, category, quantity, status) VALUES
            ('Legacy Shirt', 'M', 'Shirt', 10, 'Active')
        """))
        conn.execute(text("""
            INSERT INTO uniform_requests (user_id, uniform_id, request_date, request_reason, status, issued_date)
            SELECT u.id, uni.id, CURRENT_DATE, 'Legacy request', 'Issued', CURRENT_DATE
            FROM users u, uniforms uni
            WHERE u.email = 'staff@test.local' AND uni.uniform_name = 'Legacy Shirt'
        """))
        conn.execute(text(MIGRATION1_SQL))
        conn.execute(text(MIGRATION2_SQL))
        conn.execute(text(MIGRATION3_SQL))
        conn.execute(text(MIGRATION4_SQL))
        conn.execute(text(MIGRATION5_SQL))

    flask_app = create_app()
    flask_app.config["TESTING"] = True
    # Keep CSRF_ENABLED = True to verify real CSRF protection
    yield flask_app


@pytest.fixture
def client(app):
    return app.test_client()


def test_01_02_admin_creation_and_login(app, client):
    # Scenario 1: Bootstrap Administrator account (simulating create_admin.py logic)
    eng = _test_engine()
    with eng.begin() as conn:
        uid = conn.execute(text("""
            INSERT INTO users (name, email, password, role, employee_id, is_active)
            VALUES ('Main Admin', 'admin@test.local', :pw, 'Administrator', 'ADM-001', TRUE)
            RETURNING id
        """), {"pw": generate_password_hash("AdminPass123!")}).scalar()
        conn.execute(text("""
            INSERT INTO employees (user_id, employee_code, full_name, employment_type, employment_status)
            VALUES (:uid, 'ADM-001', 'Main Admin', 'Permanent', 'Active')
        """), {"uid": uid})

    # Scenario 2: Administrator login redirects to /admin/dashboard
    r = _login(client, "admin@test.local", "AdminPass123!")
    assert r.status_code == 302 and "/admin/dashboard" in r.headers["Location"]
    dash = client.get("/admin/dashboard")
    assert dash.status_code == 200 and b"Administrator Dashboard" in dash.data


def test_03_04_05_06_rbac_and_privilege_escalation(app, client):
    # Scenario 3 & 4: Staff cannot access administrator pages
    _login(client, "staff@test.local", "StaffPass1!")
    r_adm = client.get("/admin/dashboard", follow_redirects=False)
    assert r_adm.status_code == 302 and "/staff/dashboard" in r_adm.headers["Location"]
    r_emps = client.get("/admin/employees", follow_redirects=False)
    assert r_emps.status_code == 302 and "/staff/dashboard" in r_emps.headers["Location"]

    # Scenario 5: Supervisor cannot access admin pages or assign administrator roles
    _login(client, "sup@test.local", "SupervisorPass1!")
    token = _csrf(client, "/supervisor/uniforms/add")
    r_sup_adm = client.post("/admin/employees/add", data={
        "csrf_token": token,
        "full_name": "Evil Admin",
        "email": "evil@test.local",
        "password": "Password123!",
        "employee_code": "EMP-EVIL",
        "role": "Administrator",
    }, follow_redirects=False)
    assert r_sup_adm.status_code == 302 and "/supervisor/dashboard" in r_sup_adm.headers["Location"]

    # Scenario 6: No public self-registration — accounts are created by administrators only
    client.get("/logout")
    reg_token = _csrf(client, "/login")
    r_reg = client.post("/register", data={
        "csrf_token": reg_token,
        "name": "Public User",
        "email": "public_reg@test.local",
        "password": "Password123!",
        "employee_id": "EMP-PUB-1",
        "role": "Administrator",  # Attempted escalation
    })
    assert r_reg.status_code == 404
    assert client.get("/register").status_code == 404
    with app.app_context():
        assert not fetch_records("SELECT id FROM users WHERE email = 'public_reg@test.local'")


def test_07_08_09_10_departments_and_designations(app, client):
    _login(client, "admin@test.local", "AdminPass123!")
    token = _csrf(client, "/admin/departments")

    # Scenario 7: Department creation
    r1 = client.post("/admin/departments", data={
        "csrf_token": token,
        "action": "create",
        "department_code": "LOG",
        "department_name": "Logistics",
        "description": "Fleet & dispatch",
    }, follow_redirects=False)
    assert r1.status_code == 302

    # Scenario 8: Duplicate department rejection (case-insensitive)
    r2 = client.post("/admin/departments", data={
        "csrf_token": token,
        "action": "create",
        "department_code": "log",
        "department_name": "logistics",
    })
    assert r2.status_code == 400 and b"already exists" in r2.data

    with app.app_context():
        log_id = fetch_records("SELECT id FROM departments WHERE department_code = 'LOG'")[0][0]
        qc_id = fetch_records("SELECT id FROM departments WHERE department_code = 'QC'")[0][0]

    # Scenario 9: Designation creation
    des_token = _csrf(client, "/admin/designations")
    r3 = client.post("/admin/designations", data={
        "csrf_token": des_token,
        "action": "create",
        "department_id": str(log_id),
        "designation_name": "Dispatch Coordinator",
    }, follow_redirects=False)
    assert r3.status_code == 302

    with app.app_context():
        qc_desig_id = fetch_records(
            "SELECT id FROM designations WHERE department_id = :did LIMIT 1", {"did": qc_id}
        )[0][0]

    # Scenario 10: Invalid department/designation combination rejected
    add_token = _csrf(client, "/admin/employees/add")
    r_bad = client.post("/admin/employees/add", data={
        "csrf_token": add_token,
        "full_name": "Mismatch Emp",
        "email": "mismatch@test.local",
        "password": "Password123!",
        "employee_code": "EMP-MIS-1",
        "role": "Staff Member",
        "department_id": str(log_id),
        "designation_id": str(qc_desig_id),  # Belongs to QC, not LOG
    })
    assert r_bad.status_code == 400 and b"does not belong" in r_bad.data


def test_11_12_13_14_employee_creation_and_duplicates(app, client):
    _login(client, "admin@test.local", "AdminPass123!")
    with app.app_context():
        log_id = fetch_records("SELECT id FROM departments WHERE department_code = 'LOG'")[0][0]
        desig_id = fetch_records("SELECT id FROM designations WHERE department_id = :did LIMIT 1", {"did": log_id})[0][0]

    token = _csrf(client, "/admin/employees/add")
    # Scenario 11 & 14: Employee creation & department assignment
    r = client.post("/admin/employees/add", data={
        "csrf_token": token,
        "full_name": "Rohan Verma",
        "email": "rohan@test.local",
        "password": "Password123!",
        "employee_code": "EMP-LOG-101",
        "role": "Staff Member",
        "department_id": str(log_id),
        "designation_id": str(desig_id),
        "phone_number": "9876543210",
        "joining_date": "2026-01-15",
        "employment_type": "Permanent",
    }, follow_redirects=False)
    assert r.status_code == 302

    # Scenario 12: Duplicate employee code rejected
    r_dup_code = client.post("/admin/employees/add", data={
        "csrf_token": token,
        "full_name": "Another User",
        "email": "another@test.local",
        "password": "Password123!",
        "employee_code": "emp-log-101",
        "role": "Staff Member",
    })
    assert r_dup_code.status_code == 400 and b"employee code already exists" in r_dup_code.data

    # Scenario 13: Duplicate email rejected
    r_dup_email = client.post("/admin/employees/add", data={
        "csrf_token": token,
        "full_name": "Another User",
        "email": "ROHAN@test.local",
        "password": "Password123!",
        "employee_code": "EMP-LOG-102",
        "role": "Staff Member",
    })
    assert r_dup_email.status_code == 400 and b"email already exists" in r_dup_email.data


def test_15_16_17_suspension_deactivation_session_invalidation_history(app):
    admin_client = app.test_client()
    staff_client = app.test_client()

    _login(admin_client, "admin@test.local", "AdminPass123!")
    _login(staff_client, "rohan@test.local", "Password123!")
    assert staff_client.get("/staff/dashboard").status_code == 200

    with app.app_context():
        emp_id = fetch_records("SELECT id FROM employees WHERE employee_code = 'EMP-LOG-101'")[0][0]

    # Scenario 15: Suspend employee (requires reason)
    token = _csrf(admin_client, f"/admin/employees/{emp_id}/details")
    r_no_reason = admin_client.post(f"/admin/employees/{emp_id}/status", data={
        "csrf_token": token,
        "new_status": "Suspended",
        "reason": "",
    })
    assert r_no_reason.status_code == 400

    r_susp = admin_client.post(f"/admin/employees/{emp_id}/status", data={
        "csrf_token": token,
        "new_status": "Suspended",
        "reason": "Safety audit hold",
    }, follow_redirects=False)
    assert r_susp.status_code == 302

    # Scenario 16: Existing authenticated session loses access immediately
    r_blocked = staff_client.get("/staff/dashboard", follow_redirects=False)
    assert r_blocked.status_code == 302 and "/login" in r_blocked.headers["Location"]

    # Deactivate and check status history (Scenario 17)
    token2 = _csrf(admin_client, f"/admin/employees/{emp_id}/details")
    admin_client.post(f"/admin/employees/{emp_id}/status", data={
        "csrf_token": token2,
        "new_status": "Inactive",
        "reason": "Contract ended",
    }, follow_redirects=False)

    with app.app_context():
        hist = fetch_records(
            "SELECT previous_status, new_status, reason FROM employee_status_history WHERE employee_id = :eid ORDER BY id ASC",
            {"eid": emp_id},
        )
        assert ("Active", "Suspended", "Safety audit hold") in hist
        assert ("Suspended", "Inactive", "Contract ended") in hist


def test_18_19_20_21_size_profiles_and_cross_employee_isolation(app, client):
    _login(client, "staff@test.local", "StaffPass1!")
    with app.app_context():
        shirt_cat = fetch_records("SELECT id FROM categories WHERE name = 'Shirt'")[0][0]
        trouser_cat = fetch_records("SELECT id FROM categories WHERE name = 'Trousers'")[0][0]
        size_m = fetch_records("SELECT id FROM size_options WHERE category_id = :c AND size_label = 'M'", {"c": shirt_cat})[0][0]
        size_l = fetch_records("SELECT id FROM size_options WHERE category_id = :c AND size_label = 'L'", {"c": shirt_cat})[0][0]
        size_32 = fetch_records("SELECT id FROM size_options WHERE category_id = :c AND size_label = '32'", {"c": trouser_cat})[0][0]

    token = _csrf(client, "/staff/profile")
    # Scenario 18: Create size preference
    r1 = client.post("/staff/profile/sizes", data={
        "csrf_token": token,
        "category_id": str(shirt_cat),
        "size_option_id": str(size_m),
        "measurements": "Regular fit",
    }, follow_redirects=False)
    assert r1.status_code == 302

    # Scenario 19: Update size preference
    r2 = client.post("/staff/profile/sizes", data={
        "csrf_token": token,
        "category_id": str(shirt_cat),
        "size_option_id": str(size_l),
        "measurements": "Relaxed fit",
    }, follow_redirects=False)
    assert r2.status_code == 302

    # Scenario 20: Invalid category/size combination rejected (Shirt category + Trouser size 32)
    r_bad = client.post("/staff/profile/sizes", data={
        "csrf_token": token,
        "category_id": str(shirt_cat),
        "size_option_id": str(size_32),
    })
    assert r_bad.status_code == 400

    # Scenario 21: Cross-employee profile modification impossible (route uses session["user_id"], ignores any employee_id param)
    with app.app_context():
        from models.admin_model import create_employee_account
        ok_other, msg_other, _ = create_employee_account(
            full_name="Other Employee", email="other_emp@test.local", password="Password123!",
            employee_code="EMP-OTHER-1",
        )
        assert ok_other, msg_other
        staff_uid = fetch_records("SELECT id FROM users WHERE email = 'staff@test.local'")[0][0]
        pub_uid = fetch_records("SELECT id FROM users WHERE email = 'other_emp@test.local'")[0][0]
        staff_profs = {p["category_id"]: p["size_label"] for p in get_employee_size_profiles(staff_uid)}
        pub_profs = {p["category_id"]: p["size_label"] for p in get_employee_size_profiles(pub_uid)}
        assert staff_profs[shirt_cat] == "L"
        assert pub_profs[shirt_cat] == ""  # Public user untouched


def test_22_23_24_saved_size_recommendation_and_legacy_preservation(app, client):
    with app.app_context():
        shirt_cat = fetch_records("SELECT id FROM categories WHERE name = 'Shirt'")[0][0]
        size_l = fetch_records("SELECT id FROM size_options WHERE category_id = :c AND size_label = 'L'", {"c": shirt_cat})[0][0]
        size_xl = fetch_records("SELECT id FROM size_options WHERE category_id = :c AND size_label = 'XL'", {"c": shirt_cat})[0][0]
        create_product_with_variants(
            product_code="PREF-SHIRT",
            product_name="Preferred Test Shirt",
            category_id=shirt_cat,
            variants_data=[
                {"size_option_id": size_l, "colour": "Navy", "sku": "PREF-L", "initial_stock": 0},
                {"size_option_id": size_xl, "colour": "Navy", "sku": "PREF-XL", "initial_stock": 5},
            ],
        )

    _login(client, "staff@test.local", "StaffPass1!")
    # Scenario 23: Preferred size is L (0 stock) -> shows unavailable warning and does NOT auto-substitute XL
    r_unavail = client.get("/staff/browse-uniforms")
    assert r_unavail.status_code == 200
    assert b"Preferred size (L) is currently unavailable" in r_unavail.data

    # Update preference to XL (5 stock) -> Scenario 22: recommended preferred size shown
    token = _csrf(client, "/staff/profile")
    client.post("/staff/profile/sizes", data={
        "csrf_token": token,
        "category_id": str(shirt_cat),
        "size_option_id": str(size_xl),
    })
    r_avail = client.get("/staff/browse-uniforms")
    assert b"Recommended preferred size: XL" in r_avail.data

    # Scenario 24: Legacy request preserved and unaffected by size preference changes
    hist = client.get("/staff/history")
    assert hist.status_code == 200 and b"Legacy Shirt" in hist.data


def test_25_csrf_protection(client):
    _login(client, "admin@test.local", "AdminPass123!")
    r = client.post("/admin/departments", data={
        "action": "create",
        "department_code": "NOCSRF",
        "department_name": "No CSRF",
    })
    assert r.status_code == 400


def test_26_employee_search_filter_pagination(app, client):
    _login(client, "admin@test.local", "AdminPass123!")
    token = _csrf(client, "/admin/employees/add")
    # Create enough employees to trigger page 2 (per_page=10)
    for i in range(1, 10):
        client.post("/admin/employees/add", data={
            "csrf_token": token,
            "full_name": f"Paginated Worker {i:02d}",
            "email": f"worker{i}@test.local",
            "password": "Password123!",
            "employee_code": f"EMP-PG-{i:02d}",
            "role": "Staff Member",
            "employment_type": "Contract",
        })

    r_p1 = client.get("/admin/employees?page=1")
    r_p2 = client.get("/admin/employees?page=2")
    assert r_p1.status_code == 200 and r_p2.status_code == 200
    r_search = client.get("/admin/employees?search=EMP-PG-05&employment_type=Contract")
    assert b"Paginated Worker 05" in r_search.data


def test_27_last_active_admin_protection(app, client):
    _login(client, "admin@test.local", "AdminPass123!")
    with app.app_context():
        adm_emp_id = fetch_records("SELECT id FROM employees WHERE employee_code = 'ADM-001'")[0][0]

    token = _csrf(client, f"/admin/employees/{adm_emp_id}/details")
    r_deact = client.post(f"/admin/employees/{adm_emp_id}/status", data={
        "csrf_token": token,
        "new_status": "Inactive",
        "reason": "Self-lockout test",
    })
    assert r_deact.status_code == 400

    edit_token = _csrf(client, f"/admin/employees/{adm_emp_id}/edit")
    r_demote = client.post(f"/admin/employees/{adm_emp_id}/edit", data={
        "csrf_token": edit_token,
        "employee_code": "ADM-001",
        "full_name": "Main Admin",
        "role": "Staff Member",
        "employment_type": "Permanent",
    })
    assert r_demote.status_code == 400 and b"last active Administrator" in r_demote.data


def test_28_phase2_migration_and_safe_rollback():
    eng = _test_engine()
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS phase2_rb_test CASCADE; CREATE SCHEMA phase2_rb_test;"))
        conn.execute(text("SET search_path TO phase2_rb_test"))
        conn.execute(text(SCHEMA_SQL))
        conn.execute(text(MIGRATION1_SQL))
        conn.execute(text(MIGRATION2_SQL))
        conn.execute(text(ROLLBACK2_SQL))
        tables = conn.execute(text(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='phase2_rb_test' ORDER BY table_name"
        )).scalars().all()
        assert "departments" not in tables
        assert "employees" not in tables
        assert "uniform_products" in tables
        assert "users" in tables
        conn.execute(text("DROP SCHEMA phase2_rb_test CASCADE"))
