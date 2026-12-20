import concurrent.futures
import os
import pathlib
import re
import sys
import pytest
from datetime import date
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
from models.entitlement_model import calculate_entitlement_balance, get_or_create_entitlement  # noqa: E402
from models.profile_model import save_employee_size_preference  # noqa: E402
from services.request_service import issue_approved_request, submit_eligible_request  # noqa: E402


SCHEMA_SQL = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
M1_SQL = (ROOT / "database" / "migrations" / "001_phase1_catalog_variants_inventory.sql").read_text(encoding="utf-8")
M2_SQL = (ROOT / "database" / "migrations" / "002_phase2_employee_management.sql").read_text(encoding="utf-8")
M3_SQL = (ROOT / "database" / "migrations" / "003_phase3_uniform_eligibility.sql").read_text(encoding="utf-8")
M4_SQL = (ROOT / "database" / "migrations" / "004_phase4_active_database.sql").read_text(encoding="utf-8")
M5_SQL = (ROOT / "database" / "migrations" / "005_phase5_stock_reservation.sql").read_text(encoding="utf-8")
RB3_SQL = (ROOT / "database" / "migrations" / "003_phase3_rollback.sql").read_text(encoding="utf-8")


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
        conn.execute(text("""
            INSERT INTO users (name, email, password, role, employee_id) VALUES
            ('Main Admin', 'admin@p3.local', :adm_pw, 'Administrator', 'ADM-P3-1'),
            ('Store Supervisor', 'sup@p3.local', :sup_pw, 'Store Supervisor', 'SUP-P3-1'),
            ('Prod Staff', 'prod@p3.local', :stf_pw, 'Staff Member', 'EMP-P3-1'),
            ('Other Staff', 'other@p3.local', :stf_pw, 'Staff Member', 'EMP-P3-2'),
            ('Incomplete Staff', 'incomp@p3.local', :stf_pw, 'Staff Member', 'EMP-P3-3')
        """), {
            "adm_pw": generate_password_hash("AdminPass123!"),
            "sup_pw": generate_password_hash("SupervisorPass1!"),
            "stf_pw": generate_password_hash("StaffPass1!"),
        })
        # Legacy uniform & request for Scenario 36
        conn.execute(text("""
            INSERT INTO uniforms (uniform_name, size, category, quantity, status)
            VALUES ('Legacy Shirt', 'M', 'Shirt', 10, 'Active')
        """))
        conn.execute(text("""
            INSERT INTO uniform_requests (user_id, uniform_id, request_date, request_reason, status, issued_date)
            SELECT u.id, uni.id, CURRENT_DATE, 'Legacy issuance', 'Issued', CURRENT_DATE
            FROM users u, uniforms uni
            WHERE u.email = 'prod@p3.local' AND uni.uniform_name = 'Legacy Shirt'
        """))

        conn.execute(text(M1_SQL))
        conn.execute(text(M2_SQL))
        conn.execute(text(M3_SQL))
        conn.execute(text(M4_SQL))
        conn.execute(text(M5_SQL))

        # Assign departments & designations to Prod Staff and Other Staff; leave Incomplete Staff unassigned
        conn.execute(text("""
            UPDATE employees
            SET department_id = (SELECT id FROM departments WHERE department_code = 'PROD'),
                designation_id = (SELECT id FROM designations WHERE designation_name = 'Machine Operator' LIMIT 1)
            WHERE employee_code = 'EMP-P3-1';

            UPDATE employees
            SET department_id = (SELECT id FROM departments WHERE department_code = 'ADMIN'),
                designation_id = (SELECT id FROM designations WHERE designation_name = 'HR & Admin Officer' LIMIT 1)
            WHERE employee_code = 'EMP-P3-2';
        """))

    flask_app = create_app()
    flask_app.config["TESTING"] = True
    yield flask_app


@pytest.fixture
def client(app):
    return app.test_client()


def test_01_02_03_04_05_policies_and_eligibility_rules(app, client):
    # Scenario 2: Unauthorized policy creation rejected
    _login(client, "prod@p3.local", "StaffPass1!")
    token = _csrf(client, "/staff/profile")
    r_unauth = client.post("/supervisor/policies", data={
        "csrf_token": token,
        "action": "create_policy",
        "policy_name": "Unauthorized Policy",
    }, follow_redirects=False)
    assert r_unauth.status_code == 302 and "/staff/dashboard" in r_unauth.headers["Location"]

    # Scenario 1: Admin creates policy
    _login(client, "admin@p3.local", "AdminPass123!")
    ptoken = _csrf(client, "/supervisor/policies")
    with app.app_context():
        shirt_cat = fetch_records("SELECT id FROM categories WHERE name = 'Shirt'")[0][0]
        jacket_cat = fetch_records("SELECT id FROM categories WHERE name = 'Jacket'")[0][0]
        prod_dept = fetch_records("SELECT id FROM departments WHERE department_code = 'PROD'")[0][0]
        op_desig = fetch_records("SELECT id FROM designations WHERE designation_name = 'Machine Operator' LIMIT 1")[0][0]

    r_pol = client.post("/supervisor/policies", data={
        "csrf_token": ptoken,
        "action": "create_policy",
        "policy_name": "Production Shirt Allocation",
        "category_id": str(shirt_cat),
        "maximum_quantity": "3",
        "renewal_period_months": "12",
        "unit_of_measure": "Pieces",
        "effective_from": "2026-01-01",
    }, follow_redirects=False)
    assert r_pol.status_code == 302

    # Scenario 5: Invalid policy configuration rejected (qty=0 and end < start)
    r_bad_qty = client.post("/supervisor/policies", data={
        "csrf_token": ptoken,
        "action": "create_policy",
        "policy_name": "Bad Qty",
        "category_id": str(shirt_cat),
        "maximum_quantity": "0",
        "renewal_period_months": "12",
        "effective_from": "2026-01-01",
    })
    assert r_bad_qty.status_code == 400

    r_bad_date = client.post("/supervisor/policies", data={
        "csrf_token": ptoken,
        "action": "create_policy",
        "policy_name": "Bad Dates",
        "category_id": str(shirt_cat),
        "maximum_quantity": "2",
        "renewal_period_months": "12",
        "effective_from": "2026-06-01",
        "effective_until": "2026-01-01",
    })
    assert r_bad_date.status_code == 400

    # Scenario 3 & 4: Department policy assignment & designation-specific eligibility
    with app.app_context():
        pol_id = fetch_records("SELECT id FROM uniform_policies WHERE policy_name = 'Production Shirt Allocation'")[0][0]
        jpol_id = fetch_records("SELECT id FROM uniform_policies WHERE category_id = :c LIMIT 1", {"c": jacket_cat})[0][0]

    r_dept = client.post("/supervisor/policies", data={
        "csrf_token": ptoken,
        "action": "assign_rule",
        "department_id": str(prod_dept),
        "policy_id": str(pol_id),
        "is_eligible": "1",
    }, follow_redirects=False)
    assert r_dept.status_code == 302

    r_desig = client.post("/supervisor/policies", data={
        "csrf_token": ptoken,
        "action": "assign_rule",
        "department_id": str(prod_dept),
        "designation_id": str(op_desig),
        "policy_id": str(jpol_id),
        "is_eligible": "1",
    }, follow_redirects=False)
    assert r_desig.status_code == 302


def test_06_07_08_09_10_11_12_13_14_15_16_17_18_eligibility_entitlement_and_requests(app, client):
    with app.app_context():
        shirt_cat = fetch_records("SELECT id FROM categories WHERE name = 'Shirt'")[0][0]
        size_m = fetch_records("SELECT id FROM size_options WHERE category_id = :c AND size_label = 'M'", {"c": shirt_cat})[0][0]
        size_l = fetch_records("SELECT id FROM size_options WHERE category_id = :c AND size_label = 'L'", {"c": shirt_cat})[0][0]
        size_xl = fetch_records("SELECT id FROM size_options WHERE category_id = :c AND size_label = 'XL'", {"c": shirt_cat})[0][0]
        create_product_with_variants(
            product_code="P3-SHIRT",
            product_name="Phase 3 Work Shirt",
            category_id=shirt_cat,
            variants_data=[
                {"size_option_id": size_m, "colour": "Blue", "sku": "P3S-M", "initial_stock": 10},
                {"size_option_id": size_l, "colour": "Blue", "sku": "P3S-L", "initial_stock": 10},
                {"size_option_id": size_xl, "colour": "Blue", "sku": "P3S-XL", "initial_stock": 0},
            ],
        )
        vid_m = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P3S-M'")[0][0]
        vid_l = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P3S-L'")[0][0]
        vid_xl = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P3S-XL'")[0][0]
        prod_uid = fetch_records("SELECT id FROM users WHERE email = 'prod@p3.local'")[0][0]
        prod_emp_id = fetch_records("SELECT id FROM employees WHERE user_id = :u", {"u": prod_uid})[0][0]
        pol_row = fetch_records("SELECT id, maximum_quantity, renewal_period_months, effective_from, effective_until FROM uniform_policies WHERE policy_name = 'Production Shirt Allocation'")[0]
        pol_dict = {"id": pol_row[0], "maximum_quantity": pol_row[1], "renewal_period_months": pol_row[2], "effective_from": pol_row[3], "effective_until": pol_row[4]}

        # Scenario 17: Preferred size saved as M
        save_employee_size_preference(prod_uid, shirt_cat, size_m)

        # Scenario 9 & 10: Initial & idempotent entitlement generation
        e1 = get_or_create_entitlement(prod_emp_id, pol_dict)
        e2 = get_or_create_entitlement(prod_emp_id, pol_dict)
        assert e1["id"] == e2["id"] and e1["allocated_quantity"] == 3

    # Scenario 7: Ineligible employee (ADMIN dept has no Shirt rule) rejected
    _login(client, "other@p3.local", "StaffPass1!")
    st_tok = _csrf(client, "/staff/browse-uniforms")
    r_inelig = client.post("/staff/request", data={
        "csrf_token": st_tok, "variant_id": str(vid_m), "quantity_requested": "1", "request_reason": "Need shirt"
    }, follow_redirects=True)
    assert b"No active uniform eligibility policy" in r_inelig.data

    # Scenario 8: Incomplete employee profile handled cleanly
    _login(client, "incomp@p3.local", "StaffPass1!")
    inc_tok = _csrf(client, "/staff/browse-uniforms")
    r_incomp = client.post("/staff/request", data={
        "csrf_token": inc_tok, "variant_id": str(vid_m), "quantity_requested": "1", "request_reason": "Need shirt"
    }, follow_redirects=True)
    assert b"no department assigned" in r_incomp.data

    # Scenario 6 & 17: Eligible employee sees preferred size M and submits request for qty=2
    _login(client, "prod@p3.local", "StaffPass1!")
    cat_page = client.get("/staff/browse-uniforms")
    assert b"Recommended preferred size: M" in cat_page.data
    p_tok = _csrf(client, "/staff/browse-uniforms")

    # Scenario 18: Out-of-stock XL rejected
    r_oos = client.post("/staff/request", data={
        "csrf_token": p_tok, "variant_id": str(vid_xl), "quantity_requested": "1", "request_reason": "Need XL"
    }, follow_redirects=True)
    assert b"out of stock" in r_oos.data

    # Scenario 6, 11, 13, 16: Submit qty=2 with idempotency_key -> remaining becomes 1
    r_ok = client.post("/staff/request", data={
        "csrf_token": p_tok,
        "variant_id": str(vid_m),
        "quantity_requested": "2",
        "request_reason": "Shift shirts",
        "idempotency_key": "idem-p3-001",
    }, follow_redirects=False)
    assert r_ok.status_code == 302

    # Scenario 16: Duplicate idempotency_key does not create second request
    client.post("/staff/request", data={
        "csrf_token": p_tok,
        "variant_id": str(vid_m),
        "quantity_requested": "2",
        "request_reason": "Shift shirts",
        "idempotency_key": "idem-p3-001",
    }, follow_redirects=False)

    with app.app_context():
        bal = calculate_entitlement_balance(e1["id"])
        assert bal["outstanding_quantity"] == 2 and bal["remaining_quantity"] == 1

    # Scenario 12: Excess allowance request (qty=2 when remaining=1) rejected
    r_exc = client.post("/staff/request", data={
        "csrf_token": p_tok, "variant_id": str(vid_l), "quantity_requested": "2", "request_reason": "Too many"
    }, follow_redirects=True)
    assert b"exceeds remaining allowance" in r_exc.data

    # Scenario 15: Submit qty=1 on size L and cancel -> allowance restored to 1
    client.post("/staff/request", data={
        "csrf_token": p_tok, "variant_id": str(vid_l), "quantity_requested": "1", "request_reason": "Will cancel"
    }, follow_redirects=False)
    with app.app_context():
        cancel_id = fetch_records(
            "SELECT id FROM uniform_requests WHERE user_id=:u AND variant_id=:v AND status='Pending' ORDER BY id DESC LIMIT 1",
            {"u": prod_uid, "v": vid_l},
        )[0][0]
        assert calculate_entitlement_balance(e1["id"])["remaining_quantity"] == 0

    cancel_tok = _csrf(client, "/staff/my-requests")
    client.post(f"/staff/requests/{cancel_id}/cancel", data={"csrf_token": cancel_tok}, follow_redirects=False)
    with app.app_context():
        assert calculate_entitlement_balance(e1["id"])["remaining_quantity"] == 1

    # Scenario 14: Submit qty=1 on size L and supervisor rejects with reason -> allowance restored to 1
    client.post("/staff/request", data={
        "csrf_token": p_tok, "variant_id": str(vid_l), "quantity_requested": "1", "request_reason": "Will reject"
    }, follow_redirects=False)
    with app.app_context():
        rej_id = fetch_records(
            "SELECT id FROM uniform_requests WHERE user_id=:u AND variant_id=:v AND status='Pending' ORDER BY id DESC LIMIT 1",
            {"u": prod_uid, "v": vid_l},
        )[0][0]

    _login(client, "sup@p3.local", "SupervisorPass1!")
    sup_tok = _csrf(client, "/supervisor/uniforms/add")
    # Scenario 22: Reject without reason rejected
    r_noreason = client.post(f"/supervisor/requests/{rej_id}/reject", data={"csrf_token": sup_tok, "rejection_reason": ""})
    assert r_noreason.status_code == 400
    r_rej = client.post(f"/supervisor/requests/{rej_id}/reject", data={"csrf_token": sup_tok, "rejection_reason": "Wrong colour"}, follow_redirects=False)
    assert r_rej.status_code == 302
    with app.app_context():
        assert calculate_entitlement_balance(e1["id"])["remaining_quantity"] == 1


def test_19_20_21_23_24_25_transitions_timeline_and_issuance(app, client):
    _login(client, "sup@p3.local", "SupervisorPass1!")
    sup_tok = _csrf(client, "/supervisor/uniforms/add")
    with app.app_context():
        vid_m = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P3S-M'")[0][0]
        req_id = fetch_records(
            "SELECT id FROM uniform_requests WHERE variant_id = :v AND status = 'Pending' ORDER BY id DESC LIMIT 1",
            {"v": vid_m},
        )[0][0]
        ent_id = fetch_records("SELECT entitlement_id FROM uniform_requests WHERE id = :id", {"id": req_id})[0][0]
        stock_before = fetch_records("SELECT on_hand_quantity FROM inventory WHERE variant_id = :v", {"v": vid_m})[0][0]

    # Scenario 20: Invalid transition (Pending -> Complete directly) rejected
    r_bad_trans = client.post(f"/supervisor/uniform-processing/{req_id}/complete", data={"csrf_token": sup_tok}, follow_redirects=False)
    with app.app_context():
        assert fetch_records("SELECT status FROM uniform_requests WHERE id=:id", {"id": req_id})[0][0] == "Pending"

    # Scenario 19: Pending -> Under Review -> Approved -> Issued -> Completed
    assert client.post(f"/supervisor/requests/{req_id}/review", data={"csrf_token": sup_tok}, follow_redirects=False).status_code == 302
    assert client.post(f"/supervisor/requests/{req_id}/approve", data={"csrf_token": sup_tok}, follow_redirects=False).status_code == 302

    proc_tok = _csrf(client, "/supervisor/uniform-processing")
    assert client.post(f"/supervisor/uniform-processing/{req_id}/issue", data={"csrf_token": proc_tok}, follow_redirects=False).status_code == 302

    # Scenario 23, 24, 25: Stock & entitlement deducted by 2; duplicate issue blocked
    with app.app_context():
        stock_after = fetch_records("SELECT on_hand_quantity FROM inventory WHERE variant_id = :v", {"v": vid_m})[0][0]
        assert stock_after == stock_before - 2
        bal = calculate_entitlement_balance(ent_id)
        assert bal["issued_quantity"] == 2 and bal["outstanding_quantity"] == 0 and bal["remaining_quantity"] == 1

    r_dup_issue = client.post(f"/supervisor/uniform-processing/{req_id}/issue", data={"csrf_token": proc_tok})
    assert r_dup_issue.status_code == 400
    with app.app_context():
        assert fetch_records("SELECT on_hand_quantity FROM inventory WHERE variant_id = :v", {"v": vid_m})[0][0] == stock_after

    assert client.post(f"/supervisor/uniform-processing/{req_id}/complete", data={"csrf_token": proc_tok}, follow_redirects=False).status_code == 302

    # Scenario 21: Request timeline shows all real events
    tl = client.get(f"/supervisor/requests/{req_id}/timeline")
    assert tl.status_code == 200
    for word in (b"Pending", b"Under Review", b"Approved", b"Issued", b"Completed"):
        assert word in tl.data


def test_26_27_28_concurrency_and_atomic_rollback(app):
    # Scenario 26: Concurrent request submissions cannot exceed remaining allowance (remaining=1)
    with app.app_context():
        prod_uid = fetch_records("SELECT id FROM users WHERE email = 'prod@p3.local'")[0][0]
        vid_l = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P3S-L'")[0][0]

    def _concurrent_submit(idx):
        with app.app_context():
            return submit_eligible_request(
                user_id=prod_uid,
                variant_id_raw=vid_l,
                quantity_raw=1,
                request_reason=f"Concurrent req {idx}",
            )

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_concurrent_submit, [1, 2]))

    successes = [r for r in results if r[0] is True]
    assert len(successes) == 1, f"Expected exactly 1 concurrent request to succeed, got {results}"
    win_req_id = successes[0][2]

    # Approve the winning request, set stock of P3S-L to 1, and test Scenario 27 (concurrent issuance)
    with app.app_context():
        sup_uid = fetch_records("SELECT id FROM users WHERE email = 'sup@p3.local'")[0][0]
        from services.request_service import transition_request_status
        ok_app, _ = transition_request_status(win_req_id, "Approved", sup_uid, "Store Supervisor", "OK")
        assert ok_app

        # Scenario 28: Atomic rollback when issuance fails mid-transaction
        stock_pre_fail = fetch_records("SELECT on_hand_quantity FROM inventory WHERE variant_id = :v", {"v": vid_l})[0][0]
        with pytest.raises(RuntimeError):
            issue_approved_request(win_req_id, sup_uid, simulate_failure=True)
        assert fetch_records("SELECT status FROM uniform_requests WHERE id=:id", {"id": win_req_id})[0][0] == "Approved"
        assert fetch_records("SELECT on_hand_quantity FROM inventory WHERE variant_id = :v", {"v": vid_l})[0][0] == stock_pre_fail

    def _concurrent_issue(_):
        with app.app_context():
            return issue_approved_request(win_req_id, sup_uid)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        issue_results = list(pool.map(_concurrent_issue, [1, 2]))

    issue_successes = [r for r in issue_results if r[0] is True]
    assert len(issue_successes) == 1, f"Expected exactly 1 concurrent issue to succeed, got {issue_results}"


def test_29_30_renewal_boundary_and_historical_preservation(app):
    with app.app_context():
        prod_uid = fetch_records("SELECT id FROM users WHERE email = 'prod@p3.local'")[0][0]
        prod_emp_id = fetch_records("SELECT id FROM employees WHERE user_id = :u", {"u": prod_uid})[0][0]
        pol_row = fetch_records("SELECT id, maximum_quantity, renewal_period_months, effective_from, effective_until FROM uniform_policies WHERE policy_name = 'Production Shirt Allocation'")[0]
        pol_dict = {"id": pol_row[0], "maximum_quantity": pol_row[1], "renewal_period_months": pol_row[2], "effective_from": pol_row[3], "effective_until": pol_row[4]}

        # Scenario 29: Next renewal year (2027-01-15) creates a fresh entitlement period
        e_2026 = get_or_create_entitlement(prod_emp_id, pol_dict, as_of_date=date(2026, 6, 1))
        e_2027 = get_or_create_entitlement(prod_emp_id, pol_dict, as_of_date=date(2027, 1, 15))
        assert e_2026["id"] != e_2027["id"]
        assert e_2027["period_start"] == "2027-01-01" and e_2027["allocated_quantity"] == 3

        # Scenario 30: Changing policy maximum_quantity does NOT retroactively alter 2026 entitlement
        from models import db
        db.session.execute(text("UPDATE uniform_policies SET maximum_quantity = 10 WHERE id = :id"), {"id": pol_dict["id"]})
        db.session.commit()
        alloc_2026 = fetch_records("SELECT allocated_quantity FROM employee_entitlements WHERE id = :id", {"id": e_2026["id"]})[0][0]
        assert alloc_2026 == 3


def test_31_32_33_34_exceptions_and_isolation(app, client):
    # Scenario 31: Employee submits exception request
    _login(client, "prod@p3.local", "StaffPass1!")
    with app.app_context():
        vid_m = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P3S-M'")[0][0]
        prod_req_id = fetch_records(
            "SELECT id FROM uniform_requests WHERE variant_id = :v ORDER BY id ASC LIMIT 1", {"v": vid_m}
        )[0][0]
        other_uid = fetch_records("SELECT id FROM users WHERE email = 'other@p3.local'")[0][0]

    ex_tok = _csrf(client, "/staff/exceptions")
    r_sub = client.post("/staff/exceptions", data={
        "csrf_token": ex_tok,
        "variant_id": str(vid_m),
        "exception_type": "Damaged uniform",
        "requested_quantity": "1",
        "reason": "Torn on assembly line",
    }, follow_redirects=False)
    assert r_sub.status_code == 302

    with app.app_context():
        exc_id = fetch_records("SELECT id FROM uniform_exception_requests ORDER BY id DESC LIMIT 1")[0][0]

    # Scenario 34: Cross-employee request timeline isolation
    _login(client, "other@p3.local", "StaffPass1!")
    r_cross = client.get(f"/staff/requests/{prod_req_id}/timeline", follow_redirects=False)
    assert r_cross.status_code == 403

    # Scenario 33: Old Administrator URL only forwards to the Store Manager page (no action taken there)
    _login(client, "sup@p3.local", "SupervisorPass1!")
    sup_tok = _csrf(client, "/supervisor/uniforms/add")
    r_sup_exc = client.post("/admin/exceptions", data={
        "csrf_token": sup_tok, "exception_id": str(exc_id), "decision": "Approved"
    }, follow_redirects=False)
    assert r_sup_exc.status_code == 307 and "/supervisor/exceptions" in r_sup_exc.headers["Location"]  # forwarded, not processed

    # Scenario 32: Store Manager approves exception from their own workspace -> grants +1 allocation
    assert client.get("/supervisor/exceptions").status_code == 200
    adm_tok = _csrf(client, "/supervisor/exceptions")
    r_adm_exc = client.post("/supervisor/exceptions", data={
        "csrf_token": adm_tok,
        "exception_id": str(exc_id),
        "decision": "Approved",
        "review_notes": "Verified damage report",
    }, follow_redirects=False)
    assert r_adm_exc.status_code == 302

    with app.app_context():
        assert fetch_records("SELECT status FROM uniform_exception_requests WHERE id=:id", {"id": exc_id})[0][0] == "Approved"
        assert fetch_records("SELECT COUNT(*) FROM entitlement_transactions WHERE idempotency_key=:k", {"k": f"EXC-{exc_id}"})[0][0] == 1


def test_35_36_phase3_migration_rollback_and_legacy_preservation(app, client):
    # Scenario 36: Legacy request & history preserved
    _login(client, "prod@p3.local", "StaffPass1!")
    hist = client.get("/staff/history")
    assert hist.status_code == 200 and b"Legacy Shirt" in hist.data

    # Scenario 35: Isolated Phase 3 migration + rollback verification
    eng = _test_engine()
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS phase3_rb_test CASCADE; CREATE SCHEMA phase3_rb_test;"))
        conn.execute(text("SET search_path TO phase3_rb_test"))
        conn.execute(text(SCHEMA_SQL))
        conn.execute(text(M1_SQL))
        conn.execute(text(M2_SQL))
        conn.execute(text(M3_SQL))
        conn.execute(text(RB3_SQL))
        tables = conn.execute(text(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='phase3_rb_test' ORDER BY table_name"
        )).scalars().all()
        assert "uniform_policies" not in tables
        assert "employee_entitlements" not in tables
        assert "employees" in tables
        assert "uniform_products" in tables
        conn.execute(text("DROP SCHEMA phase3_rb_test CASCADE"))
