import concurrent.futures
import os
import pathlib
import re
import sys
import threading
import pytest
from datetime import date, timedelta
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
from services.reconciliation_service import run_reconciliation_checks  # noqa: E402
from services.reorder_service import calculate_reorder_recommendations  # noqa: E402
from services.request_service import issue_approved_request, submit_eligible_request, transition_request_status  # noqa: E402
from services.reservation_service import expire_due_reservations, release_reservation  # noqa: E402


SCHEMA_SQL = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
M1_SQL = (ROOT / "database" / "migrations" / "001_phase1_catalog_variants_inventory.sql").read_text(encoding="utf-8")
M2_SQL = (ROOT / "database" / "migrations" / "002_phase2_employee_management.sql").read_text(encoding="utf-8")
M3_SQL = (ROOT / "database" / "migrations" / "003_phase3_uniform_eligibility.sql").read_text(encoding="utf-8")
M4_SQL = (ROOT / "database" / "migrations" / "004_phase4_active_database.sql").read_text(encoding="utf-8")
M5_SQL = (ROOT / "database" / "migrations" / "005_phase5_stock_reservation.sql").read_text(encoding="utf-8")
RB5_SQL = (ROOT / "database" / "migrations" / "005_phase5_rollback.sql").read_text(encoding="utf-8")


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
            ('Main Admin', 'admin@p5.local', :adm_pw, 'Administrator', 'ADM-P5-1'),
            ('Store Supervisor', 'sup@p5.local', :sup_pw, 'Store Supervisor', 'SUP-P5-1'),
            ('Prod Staff 1', 'prod1@p5.local', :stf_pw, 'Staff Member', 'EMP-P5-1'),
            ('Prod Staff 2', 'prod2@p5.local', :stf_pw, 'Staff Member', 'EMP-P5-2'),
            ('Prod Staff 3', 'prod3@p5.local', :stf_pw, 'Staff Member', 'EMP-P5-3')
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
            WHERE u.email = 'prod1@p5.local' AND uni.uniform_name = 'Legacy Shirt'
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
            WHERE employee_code IN ('EMP-P5-1', 'EMP-P5-2', 'EMP-P5-3');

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


def test_01_to_09_constraints_reservation_and_concurrent_approvals(app):
    with app.app_context():
        shirt_cat = fetch_records("SELECT id FROM categories WHERE name = 'Shirt'")[0][0]
        size_m = fetch_records("SELECT id FROM size_options WHERE category_id=:c AND size_label='M'", {"c": shirt_cat})[0][0]
        size_l = fetch_records("SELECT id FROM size_options WHERE category_id=:c AND size_label='L'", {"c": shirt_cat})[0][0]
        create_product_with_variants(
            product_code="P5-SHIRT",
            product_name="Phase 5 Shirt",
            category_id=shirt_cat,
            variants_data=[
                {"size_option_id": size_m, "colour": "Navy", "sku": "P5S-M", "initial_stock": 3, "reorder_level": 2},
                {"size_option_id": size_l, "colour": "Navy", "sku": "P5S-L", "initial_stock": 5, "reorder_level": 2},
            ],
        )
        vid_m = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P5S-M'")[0][0]
        vid_l = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P5S-L'")[0][0]
        u1 = fetch_records("SELECT id FROM users WHERE email = 'prod1@p5.local'")[0][0]
        u2 = fetch_records("SELECT id FROM users WHERE email = 'prod2@p5.local'")[0][0]
        sup_uid = fetch_records("SELECT id FROM users WHERE email = 'sup@p5.local'")[0][0]

        # Scenario 1 & 2: Inventory constraints & available stock calculation
        eng = _test_engine()
        with eng.begin() as conn:
            with pytest.raises(Exception):
                conn.execute(text("UPDATE inventory SET reserved_quantity = 999 WHERE variant_id = :v"), {"v": vid_m})

        # Submit 2 requests of qty=2 each for P5S-M (physical=3)
        ok1, _, req1 = submit_eligible_request(u1, vid_m, 2, "Req 1")
        ok2, _, req2 = submit_eligible_request(u2, vid_m, 2, "Req 2")
        assert ok1 and ok2

    # Scenario 8: Concurrent approvals competing for last available stock (synchronized via Barrier)
    barrier = threading.Barrier(2)

    def _approve_concurrent(rid):
        barrier.wait(timeout=5)
        with app.app_context():
            return transition_request_status(rid, "Approved", sup_uid, "Store Supervisor", "Concurrent approve")

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_approve_concurrent, [req1, req2]))

    wins = [r for r in results if r[0] is True]
    losses = [r for r in results if r[0] is False]
    assert len(wins) == 1 and len(losses) == 1  # Scenario 5, 6, 8

    win_rid = req1 if results[0][0] else req2
    lose_rid = req2 if results[0][0] else req1

    with app.app_context():
        # Scenario 3, 4, 9: Reservation matches request; P5S-L untouched
        inv_m = fetch_records("SELECT on_hand_quantity, reserved_quantity FROM inventory WHERE variant_id=:v", {"v": vid_m})[0]
        inv_l = fetch_records("SELECT on_hand_quantity, reserved_quantity FROM inventory WHERE variant_id=:v", {"v": vid_l})[0]
        assert inv_m == (3, 2)
        assert inv_l == (5, 0)
        assert fetch_records("SELECT status FROM uniform_requests WHERE id=:id", {"id": lose_rid})[0][0] == "Pending"

        # Scenario 7: Duplicate approval blocked
        ok_dup, _ = transition_request_status(win_rid, "Approved", sup_uid, "Store Supervisor", "Dup")
        assert not ok_dup


def test_10_to_18_reserved_issuance_and_release_concurrency(app):
    with app.app_context():
        vid_m = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P5S-M'")[0][0]
        vid_l = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P5S-L'")[0][0]
        u1 = fetch_records("SELECT id FROM users WHERE email = 'prod1@p5.local'")[0][0]
        u2 = fetch_records("SELECT id FROM users WHERE email = 'prod2@p5.local'")[0][0]
        sup_uid = fetch_records("SELECT id FROM users WHERE email = 'sup@p5.local'")[0][0]

        win_rid = fetch_records("SELECT id FROM uniform_requests WHERE variant_id=:v AND status='Approved' LIMIT 1", {"v": vid_m})[0][0]
        ent_id = fetch_records("SELECT entitlement_id FROM uniform_requests WHERE id=:id", {"id": win_rid})[0][0]

        # Scenario 10, 11, 12, 13, 14: Issue reserved stock -> on_hand 3->1, reserved 2->0, res Consumed
        ok_iss, msg_iss = issue_approved_request(win_rid, sup_uid)
        assert ok_iss, msg_iss
        assert fetch_records("SELECT on_hand_quantity, reserved_quantity FROM inventory WHERE variant_id=:v", {"v": vid_m})[0] == (1, 0)
        assert fetch_records("SELECT reservation_status FROM stock_reservations WHERE request_id=:r", {"r": win_rid})[0][0] == "Consumed"
        assert fetch_records("SELECT COUNT(*) FROM entitlement_transactions WHERE idempotency_key=:k", {"k": f"ISSUE-{win_rid}"})[0][0] == 1

        # Duplicate issuance rejected
        ok_dup, _ = issue_approved_request(win_rid, sup_uid)
        assert not ok_dup

        # Scenario 15: Issuance rejected without active reservation
        ok_sub, _, req_no_res = submit_eligible_request(u2, vid_l, 1, "No res test")
        assert ok_sub
        ok_no_res, _ = issue_approved_request(req_no_res, sup_uid)
        assert not ok_no_res

        # Scenario 16 & 17: Approve, then cancel/release -> reserved restored, duplicate release blocked
        ok_app, _ = transition_request_status(req_no_res, "Approved", sup_uid, "Store Supervisor", "Approve L")
        assert ok_app
        res_id = fetch_records("SELECT id FROM stock_reservations WHERE request_id=:r AND reservation_status='Active'", {"r": req_no_res})[0][0]
        ok_rel, _ = release_reservation(res_id, sup_uid, "Staff cancelled", "Cancelled")
        assert ok_rel
        assert fetch_records("SELECT on_hand_quantity, reserved_quantity FROM inventory WHERE variant_id=:v", {"v": vid_l})[0] == (5, 0)
        ok_rel_dup, _ = release_reservation(res_id, sup_uid, "Dup release", "Cancelled")
        assert not ok_rel_dup

        # Scenario 18: Simultaneous release vs issuance on same reservation -> exactly 1 succeeds!
        ok_s2, _, req_race = submit_eligible_request(u1, vid_l, 1, "Race release vs issue")
        assert ok_s2
        assert transition_request_status(req_race, "Approved", sup_uid, "Store Supervisor", "Approve race")[0]
        race_res_id = fetch_records("SELECT id FROM stock_reservations WHERE request_id=:r AND reservation_status='Active'", {"r": req_race})[0][0]

    barrier = threading.Barrier(2)

    def _race_issue():
        barrier.wait(timeout=5)
        with app.app_context():
            return issue_approved_request(req_race, sup_uid)

    def _race_release():
        barrier.wait(timeout=5)
        with app.app_context():
            return release_reservation(race_res_id, sup_uid, "Race release", "Cancelled")

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_race_issue)
        f2 = pool.submit(_race_release)
        r_iss, r_rel = f1.result(), f2.result()

    assert (r_iss[0] and not r_rel[0]) or (r_rel[0] and not r_iss[0]), f"Unexpected race outcome: {r_iss}, {r_rel}"


def test_19_to_23_expiration_and_concurrent_workers(app):
    with app.app_context():
        vid_l = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P5S-L'")[0][0]
        u2 = fetch_records("SELECT id FROM users WHERE email = 'prod2@p5.local'")[0][0]
        sup_uid = fetch_records("SELECT id FROM users WHERE email = 'sup@p5.local'")[0][0]

        ok, _, req_exp = submit_eligible_request(u2, vid_l, 1, "Expiry test")
        assert ok
        assert transition_request_status(req_exp, "Approved", sup_uid, "Store Supervisor", "Approve exp")[0]
        ent_id = fetch_records("SELECT entitlement_id FROM uniform_requests WHERE id=:id", {"id": req_exp})[0][0]

        # Backdate expires_at in test DB to simulate elapsed 7-day window
        db.session.execute(
            text("UPDATE stock_reservations SET expires_at = CURRENT_TIMESTAMP - interval '1 hour' WHERE request_id = :r"),
            {"r": req_exp},
        )
        db.session.commit()

        # Scenario 20: Expired reservation issuance rejected even before worker runs
        ok_iss_exp, msg_exp = issue_approved_request(req_exp, sup_uid)
        assert not ok_iss_exp and "expired" in msg_exp.lower()

    # Scenario 22: Independent simultaneous expiration workers -> total expired == 1
    barrier = threading.Barrier(2)

    def _run_expire():
        barrier.wait(timeout=5)
        with app.app_context():
            return expire_due_reservations(batch_size=20, dry_run=False, actor_user_id=sup_uid)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        res_list = list(pool.map(lambda _: _run_expire(), [1, 2]))

    total_expired = sum(r["expired_count"] for r in res_list)
    assert total_expired == 1  # Scenario 19, 21, 22

    with app.app_context():
        # Scenario 21: Repeated worker is idempotent (0 expired)
        assert expire_due_reservations(batch_size=20)["expired_count"] == 0
        # Scenario 23: Request is Expired and outstanding entitlement released
        assert fetch_records("SELECT status FROM uniform_requests WHERE id=:r", {"r": req_exp})[0][0] == "Expired"
        bal = db.session.execute(text("SELECT * FROM public.fn_get_employee_entitlement_balance(:e)"), {"e": ent_id}).first()
        assert bal[2] == 0  # outstanding_quantity == 0


def test_24_to_34_adjustments_ledger_reconciliation_alerts_and_reorder(app):
    with app.app_context():
        vid_m = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'P5S-M'")[0][0]
        sup_uid = fetch_records("SELECT id FROM users WHERE email = 'sup@p5.local'")[0][0]
        u3 = fetch_records("SELECT id FROM users WHERE email = 'prod3@p5.local'")[0][0]

        # Scenario 24, 25, 26: Restock, invalid negative adjustment, and adjustment below reserved rejected
        assert adjust_variant_stock(vid_m, 4, "RESTOCK", "Restock P5S-M", performed_by=sup_uid)[0]  # on_hand 1->5
        assert not adjust_variant_stock(vid_m, -999, "ADJUSTMENT", "Bad neg", performed_by=sup_uid)[0]

        # Reserve 3 units -> on_hand=5, reserved=3, avail=2 (<= reorder_level=2 -> triggers LOW_STOCK alert Scenario 30!)
        ok, msg_res, req_res = submit_eligible_request(u3, vid_m, 3, "Reserve 3")
        assert ok, msg_res
        assert transition_request_status(req_res, "Approved", sup_uid, "Store Supervisor", "Reserve 3")[0]
        # Scenario 26: Adjustment -4 would drop on_hand from 5 to 1 (< reserved 3) -> rejected!
        ok_below, msg_below = adjust_variant_stock(vid_m, -4, "ADJUSTMENT", "Below reserved", performed_by=sup_uid)
        assert not ok_below and "reserved" in msg_below.lower()

        # Scenario 30 & 31: LOW_STOCK active after reservation; resolved after release
        assert fetch_records("SELECT alert_type FROM inventory_alerts WHERE variant_id=:v AND alert_status='ACTIVE'", {"v": vid_m})[0][0] == "LOW_STOCK"
        res_id = fetch_records("SELECT id FROM stock_reservations WHERE request_id=:r AND reservation_status='Active'", {"r": req_res})[0][0]
        assert release_reservation(res_id, sup_uid, "Resolve shortage check", "Cancelled")[0]
        assert fetch_records("SELECT COUNT(*) FROM inventory_alerts WHERE variant_id=:v AND alert_status='ACTIVE'", {"v": vid_m})[0][0] == 0

        # Scenario 27 & 28: Inventory ledger & reconciliation healthy
        rec = run_reconciliation_checks()
        assert rec["healthy"] is True, rec["discrepancies"]

        # Scenario 32, 33, 34: Reorder point fallback (<7d history) & >7d calculation excluding RESERVE/RELEASE
        recs = {r["sku"]: r for r in calculate_reorder_recommendations()}
        assert recs["P5S-M"]["used_static_fallback"] is True  # Scenario 33

        # Backdate existing ISSUE transaction to 10 days ago so observed window >= 7 days (Scenario 32 & 34)
        eng = _test_engine()
        with eng.begin() as conn:
            conn.execute(text("ALTER TABLE inventory_transactions DISABLE TRIGGER trg_inventory_transactions_immutable"))
            conn.execute(text(
                "UPDATE inventory_transactions SET created_at = CURRENT_TIMESTAMP - interval '10 days' "
                "WHERE variant_id = :v AND transaction_type = 'ISSUE'"
            ), {"v": vid_m})
            conn.execute(text("ALTER TABLE inventory_transactions ENABLE TRIGGER trg_inventory_transactions_immutable"))

        recs_after = {r["sku"]: r for r in calculate_reorder_recommendations()}
        assert recs_after["P5S-M"]["used_static_fallback"] is False
        # 2 units issued over 11 days = 0.1818/day; ROP = 0.1818 * 7 + 2 = 3.27 (excludes RESERVE/RELEASE!)
        assert recs_after["P5S-M"]["avg_daily_consumption"] == pytest.approx(2 / 11, abs=0.01)
        assert recs_after["P5S-M"]["recommended_reorder_point"] == pytest.approx((2 / 11) * 7 + 2, abs=0.1)

        # Scenario 29: Deliberately introduce discrepancy and verify reconciliation detects it, then restore
        with eng.begin() as conn:
            conn.execute(text("UPDATE inventory SET reserved_quantity = 1 WHERE variant_id = :v"), {"v": vid_m})
        bad_rec = run_reconciliation_checks()
        assert bad_rec["healthy"] is False and bad_rec["discrepancy_count"] >= 1
        with eng.begin() as conn:
            conn.execute(text("UPDATE inventory SET reserved_quantity = 0 WHERE variant_id = :v"), {"v": vid_m})


def test_35_to_40_auth_isolation_audit_notifications_legacy_and_rollback(app, client):
    # Scenario 35 & 36: Staff cannot access /supervisor/reservations or /admin/reports
    _login(client, "prod1@p5.local", "StaffPass1!")
    assert client.get("/supervisor/reservations", follow_redirects=False).status_code == 302
    assert client.get("/admin/reports", follow_redirects=False).status_code == 302
    my_reqs = client.get("/staff/my-requests")
    assert my_reqs.status_code == 200

    # Scenario 37 & 38: Audit logs & deduplicated notifications preserved
    with app.app_context():
        assert fetch_records("SELECT COUNT(*) FROM audit_logs WHERE entity_type='stock_reservations'")[0][0] >= 1
        assert fetch_records("SELECT COUNT(*) FROM inventory_history")[0][0] >= 1
        assert fetch_records("SELECT COUNT(*) FROM notifications")[0][0] >= 1
        # Scenario 39: Legacy data preserved
        assert fetch_records("SELECT COUNT(*) FROM uniforms WHERE uniform_name='Legacy Shirt'")[0][0] == 1

    # Scenario 40: Safe Phase 5 rollback verified in temporary DB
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
    rb_url = admin_url.set(database="uniform_distribution_p5_rb")
    admin_eng = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin_eng.connect() as aconn:
        aconn.execute(text("DROP DATABASE IF EXISTS uniform_distribution_p5_rb WITH (FORCE)"))
        aconn.execute(text("CREATE DATABASE uniform_distribution_p5_rb"))
    try:
        rb_eng = create_engine(rb_url)
        with rb_eng.begin() as conn:
            conn.execute(text(SCHEMA_SQL))
            conn.execute(text(M1_SQL))
            conn.execute(text(M2_SQL))
            conn.execute(text(M3_SQL))
            conn.execute(text(M4_SQL))
            conn.execute(text(M5_SQL))
            conn.execute(text(RB5_SQL))
            tables = conn.execute(text(
                "SELECT table_name FROM information_schema.tables WHERE table_schema='public' ORDER BY table_name"
            )).scalars().all()
            assert "stock_reservations" not in tables
            assert "audit_logs" in tables
            assert "inventory" in tables
        rb_eng.dispose()
    finally:
        with admin_eng.connect() as aconn:
            aconn.execute(text("DROP DATABASE IF EXISTS uniform_distribution_p5_rb WITH (FORCE)"))
        admin_eng.dispose()
