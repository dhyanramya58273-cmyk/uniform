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
from models.catalog_model import create_product_with_variants  # noqa: E402
from models.audit_model import get_audit_logs_paginated  # noqa: E402
from services.reconciliation_service import run_reconciliation_checks  # noqa: E402


SCHEMA_SQL = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
MIGRATION1_SQL = (ROOT / "database" / "migrations" / "001_phase1_catalog_variants_inventory.sql").read_text(encoding="utf-8")
MIGRATION2_SQL = (ROOT / "database" / "migrations" / "002_phase2_employee_management.sql").read_text(encoding="utf-8")
MIGRATION3_SQL = (ROOT / "database" / "migrations" / "003_phase3_uniform_eligibility.sql").read_text(encoding="utf-8")
MIGRATION4_SQL = (ROOT / "database" / "migrations" / "004_phase4_active_database.sql").read_text(encoding="utf-8")
MIGRATION5_SQL = (ROOT / "database" / "migrations" / "005_phase5_stock_reservation.sql").read_text(encoding="utf-8")
MIGRATION6_SQL = (ROOT / "database" / "migrations" / "006_unified_workspace_audit.sql").read_text(encoding="utf-8")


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
    resp = client.get(path)
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.get_data(as_text=True))
    return m.group(1) if m else ""


@pytest.fixture(scope="module")
def app():
    eng = _test_engine()
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        conn.execute(text(SCHEMA_SQL))
        conn.execute(text(MIGRATION1_SQL))
        conn.execute(text(MIGRATION2_SQL))
        conn.execute(text(MIGRATION3_SQL))
        conn.execute(text(MIGRATION4_SQL))
        conn.execute(text(MIGRATION5_SQL))
        conn.execute(text(MIGRATION6_SQL))

        pw = generate_password_hash("StrongPass123!")
        conn.execute(
            text(
                "INSERT INTO users (name, email, password, employee_id, role, is_active) VALUES "
                "('Demo Admin', 'demoadmin@test.local', :pw, 'ADM-DEMO', 'Administrator', TRUE), "
                "('Demo Sup', 'demosup@test.local', :pw, 'SUP-DEMO', 'Store Supervisor', TRUE)"
            ),
            {"pw": pw},
        )
        # Create two active employees and one inactive employee
        u1 = conn.execute(
            text(
                "INSERT INTO users (name, email, password, employee_id, role, is_active) "
                "VALUES ('Alice Worker', 'alice@test.local', :pw, 'EMP-ALICE', 'Staff Member', TRUE) RETURNING id"
            ),
            {"pw": pw},
        ).scalar()
        u2 = conn.execute(
            text(
                "INSERT INTO users (name, email, password, employee_id, role, is_active) "
                "VALUES ('Bob Worker', 'bob@test.local', :pw, 'EMP-BOB', 'Staff Member', TRUE) RETURNING id"
            ),
            {"pw": pw},
        ).scalar()
        u3 = conn.execute(
            text(
                "INSERT INTO users (name, email, password, employee_id, role, is_active) "
                "VALUES ('Inactive Worker', 'inactive@test.local', :pw, 'EMP-INACT', 'Staff Member', FALSE) RETURNING id"
            ),
            {"pw": pw},
        ).scalar()

        dept_id = conn.execute(text("SELECT id FROM departments WHERE department_name = 'Production' LIMIT 1")).scalar()
        des_id = conn.execute(
            text(
                "INSERT INTO designations (designation_name, department_id, is_active) "
                "VALUES ('Operator', :d, TRUE) RETURNING id"
            ),
            {"d": dept_id},
        ).scalar()

        conn.execute(
            text(
                "INSERT INTO employees (user_id, employee_code, full_name, department_id, designation_id, employment_type, employment_status) VALUES "
                "(:u1, 'EMP-ALICE', 'Alice Worker', :d, :des, 'Permanent', 'Active'), "
                "(:u2, 'EMP-BOB', 'Bob Worker', :d, :des, 'Permanent', 'Active'), "
                "(:u3, 'EMP-INACT', 'Inactive Worker', :d, :des, 'Permanent', 'Suspended')"
            ),
            {"u1": u1, "u2": u2, "u3": u3, "d": dept_id, "des": des_id},
        )

    flask_app = create_app()
    flask_app.config["TESTING"] = True
    flask_app.config["DEMO_MODE"] = True

    with flask_app.app_context():
        from models import fetch_records
        size_m_id = fetch_records("SELECT id FROM size_options WHERE category_id = 1 AND size_label = 'M' LIMIT 1")[0][0]
        ok, msg, pid = create_product_with_variants(
            product_code="DEMO-SHIRT",
            product_name="Demo Industrial Shirt",
            category_id=1,
            description="Demo shirt",
            variants_data=[
                {
                    "size_option_id": size_m_id,
                    "sku": "DEMO-SHIRT-M",
                    "colour": "Navy",
                    "initial_stock": 10,
                    "reorder_level": 2,
                }
            ],
        )
        assert ok, msg
    return flask_app


def test_01_demo_mode_auth_and_unauthenticated_rejection(app):
    client = app.test_client()

    # Unauthenticated access rejected
    for path in ("/admin/dashboard", "/supervisor/dashboard", "/staff/dashboard"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code == 302
        assert "/login" in r.headers["Location"]

    # No public self-registration route exists
    r_reg_get = client.get("/register")
    assert r_reg_get.status_code == 404

    csrf = _csrf(client, "/login?role=admin")
    r_reg_post = client.post(
        "/register",
        data={
            "csrf_token": csrf,
            "name": "Hacker",
            "email": "hacker@test.local",
            "employee_id": "HACK-1",
            "password": "Password123!",
        },
    )
    assert r_reg_post.status_code == 404

    # Direct Staff / Supervisor login disabled in DEMO_MODE (password hashes preserved!)
    r_staff = client.post(
        "/login",
        data={"csrf_token": csrf, "email": "alice@test.local", "password": "StrongPass123!"},
    )
    assert r_staff.status_code == 403

    r_sup = client.post(
        "/login",
        data={"csrf_token": csrf, "email": "demosup@test.local", "password": "StrongPass123!"},
    )
    assert r_sup.status_code == 403

    # When DEMO_MODE=False, original login works (RBAC preserved)
    app.config["DEMO_MODE"] = False
    try:
        r_sup_ok = client.post(
            "/login",
            data={"csrf_token": _csrf(client, "/login?role=admin"), "email": "demosup@test.local", "password": "StrongPass123!"},
            follow_redirects=False,
        )
        assert r_sup_ok.status_code == 302
        assert "/supervisor/dashboard" in r_sup_ok.headers["Location"]

        # Supervisor cannot escalate to /workspace/switch
        with client.session_transaction() as sess:
            sup_csrf = sess["_csrf_token"]
        r_esc = client.post("/workspace/switch", data={"csrf_token": sup_csrf, "workspace": "Administrator"})
        assert r_esc.status_code == 302
        assert "/supervisor/dashboard" in r_esc.headers["Location"]
        client.get("/logout")
    finally:
        app.config["DEMO_MODE"] = True


def test_02_workspace_switching_validation_and_end_to_end_demo(app):
    client = app.test_client()
    csrf = _csrf(client, "/login?role=admin")
    r_login = client.post(
        "/login",
        data={"csrf_token": csrf, "email": "demoadmin@test.local", "password": "StrongPass123!"},
        follow_redirects=False,
    )
    assert r_login.status_code == 302
    assert "/admin/dashboard" in r_login.headers["Location"]

    with client.session_transaction() as sess:
        admin_uid = sess["user_id"]

    # CSRF required on workspace switch
    r_no_csrf = client.post("/workspace/switch", data={"workspace": "Store Supervisor"})
    assert r_no_csrf.status_code == 400

    dash_csrf = _csrf(client, "/admin/dashboard")

    # Invalid workspace rejected
    r_bad_ws = client.post("/workspace/switch", data={"csrf_token": dash_csrf, "workspace": "SuperHacker"})
    assert r_bad_ws.status_code == 400

    # Configure policy & department eligibility in Administrator workspace
    eng = _test_engine()
    with eng.begin() as conn:
        alice_uid = conn.execute(text("SELECT id FROM users WHERE email = 'alice@test.local'")).scalar()
        bob_uid = conn.execute(text("SELECT id FROM users WHERE email = 'bob@test.local'")).scalar()
        inact_uid = conn.execute(text("SELECT id FROM users WHERE email = 'inactive@test.local'")).scalar()
        dept_id = conn.execute(text("SELECT id FROM departments WHERE department_name = 'Production' LIMIT 1")).scalar()
        var_id = conn.execute(text("SELECT id FROM uniform_variants WHERE sku = 'DEMO-SHIRT-M'")).scalar()

    r_pol = client.post(
        "/supervisor/policies",
        data={
            "csrf_token": dash_csrf,
            "action": "create_policy",
            "policy_name": "Demo Production Shirt Policy",
            "category_id": "1",
            "maximum_quantity": "2",
            "renewal_period_months": "12",
            "unit_of_measure": "piece",
            "effective_from": "2026-01-01",
            "is_active": "1",
        },
        follow_redirects=True,
    )
    assert r_pol.status_code == 200

    with eng.begin() as conn:
        pol_id = conn.execute(text("SELECT id FROM uniform_policies WHERE policy_name = 'Demo Production Shirt Policy'")).scalar()
        assert pol_id is not None, r_pol.get_data(as_text=True)

    r_elig = client.post(
        "/supervisor/policies",
        data={
            "csrf_token": dash_csrf,
            "action": "assign_rule",
            "department_id": str(dept_id),
            "policy_id": str(pol_id),
            "is_eligible": "1",
        },
        follow_redirects=True,
    )
    assert r_elig.status_code == 200

    # Inactive employee selection rejected
    r_inact = client.post(
        "/workspace/select-employee",
        data={"csrf_token": dash_csrf, "employee_user_id": str(inact_uid)},
    )
    assert r_inact.status_code == 400

    # Switch to Employee workspace as Alice
    r_sw_emp = client.post(
        "/workspace/switch",
        data={"csrf_token": dash_csrf, "workspace": "Employee", "employee_user_id": str(alice_uid)},
        follow_redirects=True,
    )
    assert r_sw_emp.status_code == 200
    assert b"Alice Worker" in r_sw_emp.data

    # Verify session["user_id"] is STILL admin_uid (never overwritten!)
    with client.session_transaction() as sess:
        assert sess["user_id"] == admin_uid
        assert sess["role"] == "Administrator"

    # Cross-tab check: Tab 1 queries Bob explicitly via ?emp_uid=bob_uid while session has Alice
    r_bob_tab = client.get(f"/staff/dashboard?emp_uid={bob_uid}")
    assert r_bob_tab.status_code == 200
    assert b"Bob Worker" in r_bob_tab.data

    # Submit request on behalf of Alice
    r_req = client.post(
        "/staff/request",
        data={
            "csrf_token": dash_csrf,
            "acting_employee_id": str(alice_uid),
            "variant_id": str(var_id),
            "quantity_requested": "1",
            "request_reason": "Demo uniform request",
            "idempotency_key": "demo-ws-req-001",
        },
        follow_redirects=True,
    )
    assert r_req.status_code == 200

    with eng.begin() as conn:
        req_row = conn.execute(
            text("SELECT id, user_id, status FROM uniform_requests WHERE idempotency_key = 'demo-ws-req-001'")
        ).mappings().first()
        assert req_row is not None, r_req.get_data(as_text=True)
        assert req_row["user_id"] == alice_uid
        assert req_row["status"] == "Pending"
        req_id = req_row["id"]

    # Switch to Supervisor workspace, approve (reserves stock), and issue
    r_sw_sup = client.post(
        "/workspace/switch",
        data={"csrf_token": dash_csrf, "workspace": "Store Supervisor"},
        follow_redirects=True,
    )
    assert r_sw_sup.status_code == 200
    assert b"Workspace: Store Supervisor" in r_sw_sup.data

    r_app = client.post(
        f"/supervisor/requests/{req_id}/approve",
        data={"csrf_token": dash_csrf},
        follow_redirects=True,
    )
    assert r_app.status_code == 200

    with eng.begin() as conn:
        inv = conn.execute(text("SELECT on_hand_quantity, reserved_quantity FROM inventory WHERE variant_id = :v"), {"v": var_id}).mappings().first()
        assert inv["on_hand_quantity"] == 10
        assert inv["reserved_quantity"] == 1

    r_iss = client.post(
        f"/supervisor/uniform-processing/{req_id}/issue",
        data={"csrf_token": dash_csrf},
        follow_redirects=True,
    )
    assert r_iss.status_code == 200

    with eng.begin() as conn:
        inv_after = conn.execute(text("SELECT on_hand_quantity, reserved_quantity FROM inventory WHERE variant_id = :v"), {"v": var_id}).mappings().first()
        assert inv_after["on_hand_quantity"] == 9
        assert inv_after["reserved_quantity"] == 0

    # Return to Employee workspace (Alice) and verify history & entitlement
    r_back_emp = client.get(f"/staff/my-requests?emp_uid={alice_uid}")
    assert r_back_emp.status_code == 200
    assert b"Issued" in r_back_emp.data

    # Return to Administrator workspace & inspect Audit Trail
    r_back_adm = client.post(
        "/workspace/switch",
        data={"csrf_token": dash_csrf, "workspace": "Administrator"},
        follow_redirects=True,
    )
    assert r_back_adm.status_code == 200

    with app.app_context():
        logs = get_audit_logs_paginated(entity_type="uniform_requests", per_page=10)
        req_inserts = [i for i in logs["items"] if i["entity_id"] == str(req_id) and i["action"] == "INSERT"]
        assert len(req_inserts) == 1
        assert req_inserts[0]["actor_name"] == "Demo Admin"
        assert req_inserts[0]["effective_workspace"] == "Employee"
        assert req_inserts[0]["on_behalf_of_user_id"] == alice_uid

        req_updates = [i for i in logs["items"] if i["entity_id"] == str(req_id) and i["action"] == "UPDATE"]
        assert any(u["effective_workspace"] == "Store Supervisor" and u["on_behalf_of_user_id"] is None for u in req_updates)

        recon = run_reconciliation_checks()
        assert recon["healthy"] is True


def test_03_workspace_selection_landing_and_demo_sandbox(app):
    client = app.test_client()

    # 1. Landing page (/login and /workspaces) displays 3 role cards and no staff/manager login form
    r_land = client.get("/login")
    assert r_land.status_code == 200
    assert b"Administrator" in r_land.data
    assert b"Store Manager" in r_land.data
    assert b"Staff Member" in r_land.data
    assert b"/demo/manager/select" in r_land.data  # Store Manager card -> Manager ID entry
    assert b"/demo/supervisor" in r_land.data  # sample sandbox still linked
    assert b"/demo/staff/select" in r_land.data
    assert b'name="password"' not in r_land.data

    # 2. Unauthenticated Store Manager opens sandbox directly without login page
    r_mgr = client.get("/demo/supervisor", follow_redirects=False)
    assert r_mgr.status_code == 200
    assert b"Store Manager Demonstration Dashboard" in r_mgr.data
    assert b"Switch Role" in r_mgr.data

    # 3. Unauthenticated Staff Member opens Employee ID entry directly (never redirects to /login!)
    r_staff_sel = client.get("/demo/staff/select", follow_redirects=False)
    assert r_staff_sel.status_code == 200
    assert b"Employee ID" in r_staff_sel.data
    assert b"Continue" in r_staff_sel.data
    assert b"Back to Workspace Selection" in r_staff_sel.data
    assert b"<select" not in r_staff_sel.data
    assert b"Arjun Verma" not in r_staff_sel.data
    assert b"DEMO-101" not in r_staff_sel.data
    assert b"Demonstration Sandbox" not in r_staff_sel.data
    assert b'name="password"' not in r_staff_sel.data

    demo_csrf = _csrf(client, "/demo/staff/select")

    # Invalid & inactive demo Employee IDs rejected with clear error
    r_bad_id = client.post("/demo/staff/select", data={"csrf_token": demo_csrf, "employee_code": "UNKNOWN-999"})
    assert r_bad_id.status_code == 400
    assert b"Invalid or inactive demonstration Employee ID" in r_bad_id.data

    r_inact_id = client.post("/demo/staff/select", data={"csrf_token": demo_csrf, "employee_code": "DEMO-104"})
    assert r_inact_id.status_code == 400
    assert b"Invalid or inactive demonstration Employee ID" in r_inact_id.data

    # Valid demo Employee ID (case-insensitive + trimmed) opens dashboard directly
    r_enter = client.post(
        "/demo/staff/select",
        data={"csrf_token": demo_csrf, "employee_code": "  demo-102  "},
        follow_redirects=True,
    )
    assert r_enter.status_code == 200
    assert b"Priya Nair" in r_enter.data

    # Submit sample request in sandbox, approve & issue in Store Manager sandbox
    r_sreq = client.post(
        "/demo/staff/request",
        data={"csrf_token": demo_csrf, "sku": "DEMO-SHIRT-L"},
        follow_redirects=True,
    )
    assert r_sreq.status_code == 200
    assert b"Demo request #" in r_sreq.data

    # Real production/DB endpoints remain strictly protected from unauthenticated demo users
    assert client.get("/admin/employees", follow_redirects=False).status_code == 302
    assert client.get("/supervisor/uniforms", follow_redirects=False).status_code == 302
    assert client.get("/staff/profile", follow_redirects=False).status_code == 302

    # 4. Authenticated Administrator clicking role cards opens live DB workspaces directly
    adm_csrf = _csrf(client, "/login?role=admin")
    r_adm = client.post(
        "/login",
        data={"csrf_token": adm_csrf, "next_ws": "supervisor", "email": "demoadmin@test.local", "password": "StrongPass123!"},
        follow_redirects=False,
    )
    assert r_adm.status_code == 302
    assert "/supervisor/dashboard" in r_adm.headers["Location"]

    r_ws_auth = client.get("/workspaces")
    assert r_ws_auth.status_code == 200
    assert b"/supervisor/dashboard" in r_ws_auth.data
    assert b"/workspace/select-staff" in r_ws_auth.data

    # Admin Staff entry uses Employee ID input (no dropdown or public list)
    r_sel_staff = client.get("/workspace/select-staff")
    assert r_sel_staff.status_code == 200
    assert b"<select" not in r_sel_staff.data
    assert b"Alice Worker" not in r_sel_staff.data

    staff_entry_csrf = _csrf(client, "/workspace/select-staff")
    assert client.post("/workspace/select-employee", data={"csrf_token": staff_entry_csrf, "employee_code": "EMP-INACT"}).status_code == 400
    assert client.post("/workspace/select-employee", data={"csrf_token": staff_entry_csrf, "employee_code": "NO-SUCH"}).status_code == 400

    r_adm_emp = client.post(
        "/workspace/select-employee",
        data={"csrf_token": staff_entry_csrf, "employee_code": "  emp-alice  "},
        follow_redirects=True,
    )
    assert r_adm_emp.status_code == 200
    assert b"Alice Worker" in r_adm_emp.data
    assert b"Change Employee" in r_adm_emp.data
    assert b'<select id="demo-employee-select"' not in r_adm_emp.data
    assert b'EMP-ALICE' in r_adm_emp.data

    # Authenticated Administrator visiting /demo/staff/select or /demo/supervisor is redirected to live workspace
    r_demo_redir = client.get("/demo/staff/select", follow_redirects=False)
    assert r_demo_redir.status_code == 302
    assert "/workspace/select-staff" in r_demo_redir.headers["Location"]

    r_sup_redir = client.get("/demo/supervisor", follow_redirects=False)
    assert r_sup_redir.status_code == 302
    assert "/supervisor/dashboard" in r_sup_redir.headers["Location"]


def test_04_leading_zero_numeric_codes_and_new_employee_selection(app):
    eng = _test_engine()
    pw = generate_password_hash("StrongPass123!")
    with eng.begin() as conn:
        for code, name, role, active, status in [
            ("045", "Asha Rao", "Staff Member", True, "Active"),
            ("22", "Bala Iyer", "Staff Member", True, "Active"),
            ("042", "Chitra Nair", "Staff Member", True, "Active"),
            ("69", "Dev Menon", "Staff Member", True, "Active"),
            ("071", "Sup Kishan", "Store Supervisor", True, "Active"),
            ("099", "Disabled Staff", "Staff Member", False, "Inactive"),
        ]:
            uid = conn.execute(
                text(
                    "INSERT INTO users (name, email, password, employee_id, role, is_active) "
                    "VALUES (:n, :em, :pw, :c, :r, :act) RETURNING id"
                ),
                {"n": name, "em": f"emp_{code}@test.local", "pw": pw, "c": code, "r": role, "act": active},
            ).scalar()
            conn.execute(
                text(
                    "INSERT INTO employees (user_id, employee_code, full_name, employment_type, employment_status) "
                    "VALUES (:uid, :c, :n, 'Permanent', :st)"
                ),
                {"uid": uid, "c": code, "n": name, "st": status},
            )

    client = app.test_client()
    # Unauthenticated demo cannot access live '045'
    demo_csrf = _csrf(client, "/demo/staff/select")
    assert client.post("/demo/staff/select", data={"csrf_token": demo_csrf, "employee_code": "045"}).status_code == 400

    # Authenticated Administrator can select all leading-zero & unassigned-dept active staff codes
    adm_csrf = _csrf(client, "/login?role=admin")
    assert client.post(
        "/login",
        data={"csrf_token": adm_csrf, "email": "demoadmin@test.local", "password": "StrongPass123!"},
    ).status_code == 302

    staff_csrf = _csrf(client, "/workspace/select-staff")
    for code, expected_name in [("045", b"Asha Rao"), (" 045 ", b"Asha Rao"), ("22", b"Bala Iyer"), ("042", b"Chitra Nair"), ("69", b"Dev Menon")]:
        r = client.post(
            "/workspace/select-employee",
            data={"csrf_token": staff_csrf, "employee_code": code},
            follow_redirects=True,
        )
        assert r.status_code == 200
        assert expected_name in r.data

    # Reject Store Supervisor ('071'), inactive ('099'), and stripped-zero ('45' != '045')
    for bad in ("071", "099", "45"):
        r_bad = client.post("/workspace/select-employee", data={"csrf_token": staff_csrf, "employee_code": bad})
        assert r_bad.status_code == 400

    # Changing employees requires a fresh Employee ID entry and cannot reuse the prior selection
    r_change = client.get("/workspace/change-employee", follow_redirects=True)
    assert r_change.status_code == 200
    assert b"Employee ID" in r_change.data
    assert b"Alice Worker" not in r_change.data
    with client.session_transaction() as sess:
        assert "demo_employee_user_id" not in sess


def test_05_local_only_staff_employee_id_entry(app):
    """Passwordless real Employee ID entry works only in explicit local mode; scope stays Staff Member."""
    old_demo, old_local = app.config.get("DEMO_MODE"), app.config.get("LOCAL_EMPLOYEE_ID_ACCESS")
    app.config["DEMO_MODE"] = True
    try:
        # Flag off: real codes are not accepted on the public demo entry
        app.config["LOCAL_EMPLOYEE_ID_ACCESS"] = False
        c0 = app.test_client()
        t0 = _csrf(c0, "/demo/staff/select")
        assert c0.post("/demo/staff/select", data={"csrf_token": t0, "employee_code": "045"}).status_code == 400

        app.config["LOCAL_EMPLOYEE_ID_ACCESS"] = True
        # Non-loopback client is refused even with the flag on
        cr = app.test_client()
        tr = _csrf(cr, "/demo/staff/select")
        r_remote = cr.post("/demo/staff/select", data={"csrf_token": tr, "employee_code": "045"},
                           environ_base={"REMOTE_ADDR": "10.1.2.3"})
        assert r_remote.status_code == 400

        client = app.test_client()
        for code, name in [("045", b"Asha Rao"), ("22", b"Bala Iyer"), ("69", b"Dev Menon"), ("042", b"Chitra Nair")]:
            tok = _csrf(client, "/demo/staff/select")
            r = client.post("/demo/staff/select", data={"csrf_token": tok, "employee_code": code})
            assert r.status_code == 302 and "/staff/dashboard" in r.headers["Location"]
            dash = client.get("/staff/dashboard")
            assert dash.status_code == 200 and name in dash.data
            # No administrator / store manager access from this session
            assert "/staff/dashboard" in client.get("/admin/dashboard").headers["Location"]
            assert "/staff/dashboard" in client.get("/supervisor/dashboard").headers["Location"]
            # Change Employee clears the previous employee session
            r_ch = client.get("/workspace/change-employee")
            assert "/demo/staff/select" in r_ch.headers["Location"]
            with client.session_transaction() as sess:
                assert "user_id" not in sess and "local_employee_access" not in sess

        # Leading zeros preserved; supervisors and inactive staff rejected
        for bad in ("45", "071", "099"):
            tok = _csrf(client, "/demo/staff/select")
            assert client.post("/demo/staff/select", data={"csrf_token": tok, "employee_code": bad}).status_code == 400

        # Disabling the flag invalidates an existing local employee session
        tok = _csrf(client, "/demo/staff/select")
        client.post("/demo/staff/select", data={"csrf_token": tok, "employee_code": "045"})
        app.config["LOCAL_EMPLOYEE_ID_ACCESS"] = False
        assert "/login" in client.get("/staff/dashboard").headers["Location"]
    finally:
        app.config["DEMO_MODE"], app.config["LOCAL_EMPLOYEE_ID_ACCESS"] = old_demo, old_local


def test_06_store_manager_employee_id_entry(app):
    """Store Manager opens the real workspace by Employee ID (no password) under the same local-only rule."""
    old_demo, old_local = app.config.get("DEMO_MODE"), app.config.get("LOCAL_EMPLOYEE_ID_ACCESS")
    app.config["DEMO_MODE"] = True
    try:
        # Flag off: falls back to Administrator sign-in for the Store Manager workspace
        app.config["LOCAL_EMPLOYEE_ID_ACCESS"] = False
        c0 = app.test_client()
        r0 = c0.get("/demo/manager/select")
        assert r0.status_code == 302 and "next=supervisor" in r0.headers["Location"]

        app.config["LOCAL_EMPLOYEE_ID_ACCESS"] = True
        client = app.test_client()
        page = client.get("/demo/manager/select")
        assert page.status_code == 200 and b"Store Manager Workspace" in page.data
        assert b'name="password"' not in page.data

        # Staff, inactive and unknown IDs are rejected
        for bad in ("045", "099", "NOPE-1"):
            tok = _csrf(client, "/demo/manager/select")
            assert client.post("/demo/manager/select", data={"csrf_token": tok, "employee_code": bad}).status_code == 400

        tok = _csrf(client, "/demo/manager/select")
        r = client.post("/demo/manager/select", data={"csrf_token": tok, "employee_code": "071"})
        assert r.status_code == 302 and "/supervisor/dashboard" in r.headers["Location"]
        for path in ("/supervisor/dashboard", "/supervisor/policies", "/supervisor/exceptions"):
            assert client.get(path).status_code == 200, path
        # No Administrator access from a Store Manager session
        assert "/supervisor/dashboard" in client.get("/admin/dashboard").headers["Location"]
        assert "/supervisor/dashboard" in client.get("/admin/employees").headers["Location"]

        # Change Manager clears the session and returns to manager ID entry
        r_ch = client.get("/workspace/change-employee")
        assert "/demo/manager/select" in r_ch.headers["Location"]
        with client.session_transaction() as sess:
            assert "user_id" not in sess
    finally:
        app.config["DEMO_MODE"], app.config["LOCAL_EMPLOYEE_ID_ACCESS"] = old_demo, old_local
