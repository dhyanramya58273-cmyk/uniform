import concurrent.futures
import os
import pathlib
import re
import sys
import pytest
from datetime import datetime, timezone
from sqlalchemy import create_engine, text, URL
from werkzeug.security import generate_password_hash

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ["DATABASE_URL"] = ""
os.environ["POSTGRES_DB"] = "uniform_distribution_test"

from app import create_app  # noqa: E402
from models import db, fetch_records  # noqa: E402
from models.catalog_model import adjust_variant_stock, create_product_with_variants  # noqa: E402
from services.request_service import issue_approved_request  # noqa: E402


SCHEMA_SQL = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
M1_SQL = (ROOT / "database" / "migrations" / "001_phase1_catalog_variants_inventory.sql").read_text(encoding="utf-8")
M2_SQL = (ROOT / "database" / "migrations" / "002_phase2_employee_management.sql").read_text(encoding="utf-8")
M3_SQL = (ROOT / "database" / "migrations" / "003_phase3_uniform_eligibility.sql").read_text(encoding="utf-8")
M4_SQL = (ROOT / "database" / "migrations" / "004_phase4_active_database.sql").read_text(encoding="utf-8")
M5_SQL = (ROOT / "database" / "migrations" / "005_phase5_stock_reservation.sql").read_text(encoding="utf-8")
RB4_SQL = (ROOT / "database" / "migrations" / "004_phase4_rollback.sql").read_text(encoding="utf-8")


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
            ('Main Admin', 'admin@p4.local', :adm_pw, 'Administrator', 'ADM-P4-1'),
            ('Store Supervisor', 'sup@p4.local', :sup_pw, 'Store Supervisor', 'SUP-P4-1'),
            ('Prod Staff', 'prod@p4.local', :stf_pw, 'Staff Member', 'EMP-P4-1'),
            ('Other Staff', 'other@p4.local', :stf_pw, 'Staff Member', 'EMP-P4-2')
        """), {
            "adm_pw": generate_password_hash("AdminPass123!"),
            "sup_pw": generate_password_hash("SupervisorPass1!"),
            "stf_pw": generate_password_hash("StaffPass1!"),
        })
        conn.execute(text("""
            INSERT INTO uniforms (uniform_name, size, category, quantity, status)
            VALUES ('Legacy Shirt', 'M', 'Shirt', 10, 'Active')
        """))
        conn.execute(text("""
            INSERT INTO uniform_requests (user_id, uniform_id, request_date, request_reason, status, issued_date)
            SELECT u.id, uni.id, CURRENT_DATE, 'Legacy issuance', 'Issued', CURRENT_DATE
            FROM users u, uniforms uni
            WHERE u.email = 'prod@p4.local' AND uni.uniform_name = 'Legacy Shirt'
        """))
        conn.execute(text(M1_SQL))
        conn.execute(text(M2_SQL))
        conn.execute(text(M3_SQL))
        conn.execute(text(M4_SQL))
        conn.execute(text(M5_SQL))

        conn.execute(text("""
            UPDATE employees
            SET department_id = (SELECT id FROM departments WHERE department_code = 'PROD'),
                designation_id = (SELECT id FROM designations WHERE designation_name = 'Machine Operator' LIMIT 1)
            WHERE employee_code = 'EMP-P4-1';

            INSERT INTO department_uniform_eligibility (department_id, policy_id, is_eligible)
            SELECT d.id, p.id, TRUE
            FROM departments d, uniform_policies p
            WHERE d.department_code = 'PROD' AND p.policy_name = 'Standard Shirt Policy'
            ON CONFLICT DO NOTHING;
        """))

    flask_app = create_app()
    flask_app.config["TESTING"] = True
    yield flask_app


@pytest.fixture
def client(app):
    return app.test_client()


def test_01_to_10_audit_logging_and_actor_context(app, client):
    _login(client, "admin@p4.local", "AdminPass123!")
    with app.app_context():
        admin_uid = fetch_records("SELECT id FROM users WHERE email = 'admin@p4.local'")[0][0]
        shirt_cat = fetch_records("SELECT id FROM categories WHERE name = 'Shirt'")[0][0]
        size_m = fetch_records("SELECT id FROM size_options WHERE category_id=:c AND size_label='M'", {"c": shirt_cat})[0][0]

    # Scenario 2 & 7: Product + Variant + Inventory creation via Flask request attributes actor_user_id
    _login(client, "sup@p4.local", "SupervisorPass1!")
    sup_tok = _csrf(client, "/supervisor/uniforms/add")
    with app.app_context():
        sup_uid = fetch_records("SELECT id FROM users WHERE email = 'sup@p4.local'")[0][0]

    r_add = client.post("/supervisor/uniforms/add", data={
        "csrf_token": sup_tok,
        "product_code": "P4-SHIRT",
        "product_name": "Active DB Shirt",
        "category_id": str(shirt_cat),
        "colour": "Teal",
        "sku": "P4S-M",
        "initial_stock": "8",
        "reorder_level": "5",
        "size_option_ids": [str(size_m)],
    }, follow_redirects=False)
    assert r_add.status_code == 302

    with app.app_context():
        vid = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P4S-M'")[0][0]
        inv_id = fetch_records("SELECT id FROM inventory WHERE variant_id = :v", {"v": vid})[0][0]
        prod_id = fetch_records("SELECT product_id FROM uniform_variants WHERE id = :v", {"v": vid})[0][0]

        # Scenario 1, 2, 7: Audit rows exist with source='APPLICATION' and actor_user_id=sup_uid
        a_prod = fetch_records("SELECT action, actor_user_id, source FROM audit_logs WHERE entity_type='uniform_products' AND entity_id=:id", {"id": str(prod_id)})
        a_inv = fetch_records("SELECT action, actor_user_id, source FROM audit_logs WHERE entity_type='inventory' AND entity_id=:id", {"id": str(inv_id)})
        assert a_prod and a_prod[0] == ("INSERT", sup_uid, "APPLICATION")
        assert a_inv and a_inv[0] == ("INSERT", sup_uid, "APPLICATION")

    # Scenario 3, 4, 6: Employee & Policy audit + password excluded
    _login(client, "admin@p4.local", "AdminPass123!")
    emp_tok = _csrf(client, "/admin/employees/add")
    client.post("/admin/employees/add", data={
        "csrf_token": emp_tok,
        "full_name": "Audit Worker",
        "email": "auditw@p4.local",
        "password": "SecretPassword123!",
        "employee_code": "EMP-AUD-1",
        "role": "Staff Member",
    }, follow_redirects=False)

    pol_tok = _csrf(client, "/supervisor/policies")
    client.post("/supervisor/policies", data={
        "csrf_token": pol_tok,
        "action": "create_policy",
        "policy_name": "Audit Policy",
        "category_id": str(shirt_cat),
        "maximum_quantity": "2",
        "renewal_period_months": "12",
        "effective_from": "2026-01-01",
    }, follow_redirects=False)

    with app.app_context():
        u_aud = fetch_records("SELECT new_values::text FROM audit_logs WHERE entity_type='users' AND action='INSERT' ORDER BY id DESC LIMIT 1")[0][0]
        assert "SecretPassword123" not in u_aud and "password" not in u_aud  # Scenario 6
        assert fetch_records("SELECT COUNT(*) FROM audit_logs WHERE entity_type='employees' AND actor_user_id=:u", {"u": admin_uid})[0][0] >= 1
        assert fetch_records("SELECT COUNT(*) FROM audit_logs WHERE entity_type='uniform_policies' AND actor_user_id=:u", {"u": admin_uid})[0][0] >= 1

    # Scenario 8, 9, 10: Direct SQL event -> source='DATABASE', actor_user_id IS NULL; no-op update skipped
    eng = _test_engine()
    with eng.begin() as conn:
        before_cnt = conn.execute(text("SELECT COUNT(*) FROM audit_logs")).scalar()
        # No-op update
        conn.execute(text("UPDATE inventory SET on_hand_quantity = on_hand_quantity WHERE id = :id"), {"id": inv_id})
        after_noop = conn.execute(text("SELECT COUNT(*) FROM audit_logs")).scalar()
        assert after_noop == before_cnt  # Scenario 10

        # Real DB-originated update (no app.actor_user_id set)
        conn.execute(text("UPDATE uniform_products SET description = 'DB direct edit' WHERE id = :id"), {"id": prod_id})
        db_row = conn.execute(
            text("SELECT actor_user_id, source, actor_database_role FROM audit_logs WHERE entity_type='uniform_products' AND entity_id=:id AND action='UPDATE' ORDER BY id DESC LIMIT 1"),
            {"id": str(prod_id)},
        ).first()
        assert db_row[0] is None and db_row[1] == "DATABASE" and db_row[2] is not None  # Scenario 8 & 9


def test_11_to_15_eca_low_stock_and_out_of_stock_alerts(app):
    with app.app_context():
        vid = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P4S-M'")[0][0]
        sup_uid = fetch_records("SELECT id FROM users WHERE email = 'sup@p4.local'")[0][0]

        # Current stock=8, threshold=5 -> reduce by 4 => stock=4 (<=5) -> LOW_STOCK
        ok, _ = adjust_variant_stock(vid, -4, "ADJUSTMENT", "Drop below threshold", performed_by=sup_uid)
        assert ok
        alerts = fetch_records("SELECT alert_type, alert_status, observed_quantity FROM inventory_alerts WHERE variant_id=:v AND alert_status='ACTIVE'", {"v": vid})
        assert len(alerts) == 1 and alerts[0] == ("LOW_STOCK", "ACTIVE", 4)  # Scenario 11

        # Reduce by 1 => stock=3 -> still 1 active alert (no duplicate!), updated observed_quantity=3 (Scenario 12)
        adjust_variant_stock(vid, -1, "ADJUSTMENT", "Further drop", performed_by=sup_uid)
        alerts2 = fetch_records("SELECT alert_type, observed_quantity FROM inventory_alerts WHERE variant_id=:v AND alert_status='ACTIVE'", {"v": vid})
        assert len(alerts2) == 1 and alerts2[0] == ("LOW_STOCK", 3)

        # Reduce by 3 => stock=0 -> OUT_OF_STOCK supersedes LOW_STOCK (Scenario 15)
        adjust_variant_stock(vid, -3, "ADJUSTMENT", "Depleted", performed_by=sup_uid)
        alerts3 = fetch_records("SELECT alert_type, observed_quantity FROM inventory_alerts WHERE variant_id=:v AND alert_status='ACTIVE'", {"v": vid})
        assert len(alerts3) == 1 and alerts3[0] == ("OUT_OF_STOCK", 0)

        # Restock +10 => stock=10 (>5) -> alert RESOLVED (Scenario 13)
        adjust_variant_stock(vid, 10, "RESTOCK", "PO received", performed_by=sup_uid)
        active_cnt = fetch_records("SELECT COUNT(*) FROM inventory_alerts WHERE variant_id=:v AND alert_status='ACTIVE'", {"v": vid})[0][0]
        resolved_cnt = fetch_records("SELECT COUNT(*) FROM inventory_alerts WHERE variant_id=:v AND alert_status='RESOLVED'", {"v": vid})[0][0]
        assert active_cnt == 0 and resolved_cnt == 1

        # Drop again by 6 => stock=4 -> new ACTIVE alert created (Scenario 14)
        adjust_variant_stock(vid, -6, "ADJUSTMENT", "Second shortage", performed_by=sup_uid)
        active_cnt2 = fetch_records("SELECT COUNT(*) FROM inventory_alerts WHERE variant_id=:v AND alert_status='ACTIVE'", {"v": vid})[0][0]
        assert active_cnt2 == 1
        # Restore stock back to 10 for subsequent tests
        adjust_variant_stock(vid, 6, "RESTOCK", "Restore for tests", performed_by=sup_uid)


def test_16_to_23_notifications_history_and_policy_versions(app, client):
    _login(client, "prod@p4.local", "StaffPass1!")
    with app.app_context():
        vid = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P4S-M'")[0][0]
        prod_uid = fetch_records("SELECT id FROM users WHERE email = 'prod@p4.local'")[0][0]
        other_uid = fetch_records("SELECT id FROM users WHERE email = 'other@p4.local'")[0][0]

    tok = _csrf(client, "/staff/browse-uniforms")
    client.post("/staff/request", data={
        "csrf_token": tok, "variant_id": str(vid), "quantity_requested": "1", "request_reason": "Phase 4 test"
    }, follow_redirects=False)

    with app.app_context():
        req_id = fetch_records("SELECT id FROM uniform_requests WHERE user_id=:u AND variant_id=:v ORDER BY id DESC LIMIT 1", {"u": prod_uid, "v": vid})[0][0]

    # Supervisor approves -> triggers ECA Rule 2 (history + notification, zero duplicates!)
    _login(client, "sup@p4.local", "SupervisorPass1!")
    st = _csrf(client, "/supervisor/requests")
    client.post(f"/supervisor/requests/{req_id}/approve", data={"csrf_token": st}, follow_redirects=False)

    with app.app_context():
        hist_rows = fetch_records("SELECT previous_status, new_status FROM request_status_history WHERE request_id=:id ORDER BY id ASC", {"id": req_id})
        assert hist_rows == [("New", "Pending"), ("Pending", "Approved")]  # Scenario 20 & 21 (no duplicate!)
        notifs = fetch_records("SELECT id, event_key, read_at FROM notifications WHERE recipient_user_id=:u AND related_entity_id=:r", {"u": prod_uid, "r": req_id})
        assert len(notifs) == 1 and notifs[0][1] == f"REQ-{req_id}-Approved" and notifs[0][2] is None  # Scenario 16 & 17
        nid = notifs[0][0]

    # Scenario 18: Other employee cannot see or mark Prod Staff's notification as read
    _login(client, "other@p4.local", "StaffPass1!")
    ot_tok = _csrf(client, "/staff/profile")
    r_other = client.post(f"/staff/notifications/{nid}/read", data={"csrf_token": ot_tok})
    assert r_other.status_code == 404

    # Scenario 19: Prod Staff marks notification as read
    _login(client, "prod@p4.local", "StaffPass1!")
    p_tok = _csrf(client, "/staff/notifications")
    assert b"Approved" in client.get("/staff/notifications?filter=unread").data
    client.post(f"/staff/notifications/{nid}/read", data={"csrf_token": p_tok}, follow_redirects=False)
    with app.app_context():
        assert fetch_records("SELECT read_at FROM notifications WHERE id=:id", {"id": nid})[0][0] is not None

    # Scenario 22: Employee status history generated via ECA Rule 3 (no duplicates)
    _login(client, "admin@p4.local", "AdminPass123!")
    with app.app_context():
        aud_emp_id = fetch_records("SELECT id FROM employees WHERE employee_code = 'EMP-AUD-1'")[0][0]
    dtok = _csrf(client, f"/admin/employees/{aud_emp_id}/details")
    client.post(f"/admin/employees/{aud_emp_id}/status", data={
        "csrf_token": dtok, "new_status": "Suspended", "reason": "ECA Rule 3 check"
    }, follow_redirects=False)
    with app.app_context():
        ehist = fetch_records("SELECT previous_status, new_status, reason FROM employee_status_history WHERE employee_id=:id ORDER BY id ASC", {"id": aud_emp_id})
        assert ehist == [("New", "Active", "Account created by administrator"), ("Active", "Suspended", "ECA Rule 3 check")]

    # Scenario 23: Policy version preservation via ECA Rule 4
    eng = _test_engine()
    with eng.begin() as conn:
        pol_id = conn.execute(text("SELECT id FROM uniform_policies WHERE policy_name='Audit Policy'")).scalar()
        conn.execute(text("UPDATE uniform_policies SET maximum_quantity = 5 WHERE id = :id"), {"id": pol_id})
        ver = conn.execute(text("SELECT version_number, maximum_quantity FROM uniform_policy_history WHERE policy_id=:id"), {"id": pol_id}).all()
        assert ver == [(1, 2)]


def test_24_25_26_temporal_inventory_history(app):
    eng = _test_engine()
    with eng.begin() as conn:
        inv_id = conn.execute(text("SELECT inv.id FROM inventory inv JOIN uniform_variants v ON v.id=inv.variant_id WHERE v.sku='P4S-M'")).scalar()
        t_before = conn.execute(text("SELECT valid_from FROM inventory_history WHERE inventory_id=:id AND valid_to IS NULL"), {"id": inv_id}).scalar()

        # Multiple updates in the same transaction -> sequential non-overlapping half-open intervals
        vid = conn.execute(text("SELECT variant_id FROM inventory WHERE id=:id"), {"id": inv_id}).scalar()
        conn.execute(text("CALL public.sp_adjust_inventory(:vid, -1, 'ADJUSTMENT', 'Temporal step 1', NULL)"), {"vid": vid})
        t_mid = conn.execute(text("SELECT valid_from FROM inventory_history WHERE inventory_id=:id AND valid_to IS NULL"), {"id": inv_id}).scalar()
        conn.execute(text("CALL public.sp_adjust_inventory(:vid, 1, 'RESTOCK', 'Temporal step 2', NULL)"), {"vid": vid})

        versions = conn.execute(
            text("SELECT on_hand_quantity, valid_from, valid_to FROM inventory_history WHERE inventory_id=:id ORDER BY valid_from ASC"),
            {"id": inv_id},
        ).all()
        assert len(versions) >= 3  # Scenario 24

        # Scenario 25: As-of query at t_mid returns the exact intermediate quantity (9)
        asof_qty = conn.execute(
            text("SELECT on_hand_quantity FROM inventory_history WHERE inventory_id=:id AND valid_from <= :ts AND (valid_to IS NULL OR valid_to > :ts)"),
            {"id": inv_id, "ts": t_mid},
        ).scalar()
        assert asof_qty == 9

        # Scenario 26: Overlapping interval rejected by trigger
        with pytest.raises(Exception):
            conn.execute(
                text("""
                    INSERT INTO inventory_history (inventory_id, variant_id, on_hand_quantity, reserved_quantity, available_quantity, reorder_threshold, valid_from, valid_to)
                    VALUES (:inv, :vid, 10, 0, 10, 5, :vf, NULL)
                """),
                {"inv": inv_id, "vid": vid, "vf": t_before},
            )


def test_27_to_32_stored_functions_procedures_and_concurrency(app):
    with app.app_context():
        vid = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P4S-M'")[0][0]
        prod_uid = fetch_records("SELECT id FROM users WHERE email = 'prod@p4.local'")[0][0]
        sup_uid = fetch_records("SELECT id FROM users WHERE email = 'sup@p4.local'")[0][0]
        req_id = fetch_records("SELECT id FROM uniform_requests WHERE user_id=:u AND variant_id=:v AND status='Approved' ORDER BY id DESC LIMIT 1", {"u": prod_uid, "v": vid})[0][0]
        ent_id = fetch_records("SELECT entitlement_id FROM uniform_requests WHERE id=:id", {"id": req_id})[0][0]
        prod_id, cat_id = fetch_records("SELECT id, category_id FROM uniform_products WHERE product_code='P4-SHIRT'")[0]

        # Scenario 27 & 28: Stored functions directly in SQL
        bal = db.session.execute(text("SELECT * FROM public.fn_get_employee_entitlement_balance(:eid)"), {"eid": ent_id}).first()
        assert bal[0] == 3 and bal[2] == 1 and bal[3] == 2

        elig = db.session.execute(text("SELECT eligible, reason FROM public.fn_check_uniform_eligibility(:u, :p, :c)"), {"u": prod_uid, "p": prod_id, "c": cat_id}).first()
        assert elig[0] is True

        # Scenario 29: sp_adjust_inventory rejects negative stock
        ok_neg, msg_neg = adjust_variant_stock(vid, -999, "ADJUSTMENT", "Overdraw", performed_by=sup_uid)
        assert not ok_neg and "negative" in msg_neg.lower()

    # Scenario 30, 31, 32: Concurrent sp_issue_uniform_request -> exactly 1 succeeds, stock & entitlement deducted once
    def _issue(_):
        with app.app_context():
            return issue_approved_request(req_id, sup_uid)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        res = list(pool.map(_issue, [1, 2]))
    assert len([r for r in res if r[0] is True]) == 1

    with app.app_context():
        assert fetch_records("SELECT COUNT(*) FROM entitlement_transactions WHERE idempotency_key=:k", {"k": f"ISSUE-{req_id}"})[0][0] == 1


def test_33_to_36_rollbacks_and_audit_security(app, client):
    # Scenario 33 & 34: Rolled-back transaction leaves no audit_logs or notifications
    eng = _test_engine()
    with eng.connect() as conn:
        audit_before = conn.execute(text("SELECT COUNT(*) FROM audit_logs")).scalar()
        notif_before = conn.execute(text("SELECT COUNT(*) FROM notifications")).scalar()
        conn.commit()
        trans = conn.begin()
        conn.execute(text("UPDATE uniform_requests SET status = 'Completed' WHERE status = 'Issued'"))
        trans.rollback()
        assert conn.execute(text("SELECT COUNT(*) FROM audit_logs")).scalar() == audit_before
        assert conn.execute(text("SELECT COUNT(*) FROM notifications")).scalar() == notif_before

    # Scenario 35: Unauthorized user cannot view /admin/audit-logs
    _login(client, "prod@p4.local", "StaffPass1!")
    r_unauth = client.get("/admin/audit-logs", follow_redirects=False)
    assert r_unauth.status_code == 302 and "/staff/dashboard" in r_unauth.headers["Location"]

    # Scenario 36: Cannot UPDATE or DELETE audit_logs (trigger + restricted DB role)
    with eng.begin() as conn:
        with pytest.raises(Exception):
            conn.execute(text("DELETE FROM audit_logs"))
        with pytest.raises(Exception):
            conn.execute(text("UPDATE audit_logs SET action = 'DELETE'"))


def test_37_to_40_views_legacy_and_phase4_rollback(app):
    # Scenario 37 & 38: Views accurate & legacy data preserved
    with app.app_context():
        avail_rows = fetch_records("SELECT sku, available_quantity FROM public.v_inventory_availability WHERE sku='P4S-M'")
        assert avail_rows and avail_rows[0][1] == 9
        assert fetch_records("SELECT COUNT(*) FROM public.v_department_uniform_demand")[0][0] >= 1
        assert fetch_records("SELECT COUNT(*) FROM public.v_employee_entitlement_summary")[0][0] >= 1
        assert fetch_records("SELECT COUNT(*) FROM public.v_request_status_summary")[0][0] >= 1
        assert fetch_records("SELECT COUNT(*) FROM public.v_uniform_distribution_summary")[0][0] >= 1
        assert fetch_records("SELECT COUNT(*) FROM uniforms WHERE uniform_name='Legacy Shirt'")[0][0] == 1

    # Scenario 39: Phase 4 migration + rollback verified in isolated temporary database
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    admin_url = URL.create(
        drivername="postgresql+psycopg",
        username=os.getenv("POSTGRES_USER", "postgres"),
        password=os.getenv("POSTGRES_PASSWORD", ""),
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5001")),
        database="postgres",
    )
    rb_url = admin_url.set(database="uniform_distribution_rb_test")
    admin_eng = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin_eng.connect() as aconn:
        aconn.execute(text("DROP DATABASE IF EXISTS uniform_distribution_rb_test WITH (FORCE)"))
        aconn.execute(text("CREATE DATABASE uniform_distribution_rb_test"))
    try:
        rb_eng = create_engine(rb_url)
        with rb_eng.begin() as conn:
            conn.execute(text(SCHEMA_SQL))
            conn.execute(text(M1_SQL))
            conn.execute(text(M2_SQL))
            conn.execute(text(M3_SQL))
            conn.execute(text(M4_SQL))
            conn.execute(text(RB4_SQL))
            tables = conn.execute(text(
                "SELECT table_name FROM information_schema.tables WHERE table_schema='public' ORDER BY table_name"
            )).scalars().all()
            assert "audit_logs" not in tables
            assert "inventory_alerts" not in tables
            assert "notifications" not in tables
            assert "uniform_policies" in tables
        rb_eng.dispose()
    finally:
        with admin_eng.connect() as aconn:
            aconn.execute(text("DROP DATABASE IF EXISTS uniform_distribution_rb_test WITH (FORCE)"))
        admin_eng.dispose()
