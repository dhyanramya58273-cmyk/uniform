import os
import pathlib
import sys
import pytest
from sqlalchemy import create_engine, text, URL
from werkzeug.security import generate_password_hash

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Point app to isolated test database before importing app
os.environ["DATABASE_URL"] = ""
os.environ["POSTGRES_DB"] = "uniform_distribution_test"

from app import create_app  # noqa: E402
from models import db, fetch_records  # noqa: E402
from models.catalog_model import adjust_variant_stock  # noqa: E402
SCHEMA_SQL = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
MIGRATION_SQL = (ROOT / "database" / "migrations" / "001_phase1_catalog_variants_inventory.sql").read_text(encoding="utf-8")
MIGRATION2_SQL = (ROOT / "database" / "migrations" / "002_phase2_employee_management.sql").read_text(encoding="utf-8")
MIGRATION3_SQL = (ROOT / "database" / "migrations" / "003_phase3_uniform_eligibility.sql").read_text(encoding="utf-8")
MIGRATION4_SQL = (ROOT / "database" / "migrations" / "004_phase4_active_database.sql").read_text(encoding="utf-8")
MIGRATION5_SQL = (ROOT / "database" / "migrations" / "005_phase5_stock_reservation.sql").read_text(encoding="utf-8")
ROLLBACK_SQL = (ROOT / "database" / "migrations" / "001_phase1_rollback.sql").read_text(encoding="utf-8")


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


@pytest.fixture(scope="module")
def app():
    eng = _test_engine()
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        conn.execute(text(SCHEMA_SQL))
        # Seed legacy records to test migration reconciliation (Scenario 15 & 16)
        conn.execute(text("""
            INSERT INTO users (name, email, password, role, employee_id) VALUES
            ('Supervisor User', 'sup@test.local', :sup_pw, 'Store Supervisor', 'EMP-SUP-1'),
            ('Staff User', 'staff@test.local', :stf_pw, 'Staff Member', 'EMP-STF-1')
        """), {
            "sup_pw": generate_password_hash("SupervisorPass1!"),
            "stf_pw": generate_password_hash("StaffPass1!"),
        })
        conn.execute(text("""
            INSERT INTO uniforms (uniform_name, size, category, quantity, status) VALUES
            ('Legacy Shirt', 'M', 'Shirt', 12, 'Active')
        """))
        conn.execute(text("""
            INSERT INTO uniform_requests (user_id, uniform_id, request_date, request_reason, status, issued_date)
            SELECT u.id, uni.id, CURRENT_DATE, 'Legacy issue', 'Issued', CURRENT_DATE
            FROM users u, uniforms uni
            WHERE u.email = 'staff@test.local' AND uni.uniform_name = 'Legacy Shirt'
        """))
        conn.execute(text(MIGRATION_SQL))
        conn.execute(text(MIGRATION2_SQL))
        conn.execute(text(MIGRATION3_SQL))
        conn.execute(text(MIGRATION4_SQL))
        conn.execute(text(MIGRATION5_SQL))
        # Assign legacy test staff to Production and grant Shirt eligibility for Phase 1 regression
        conn.execute(text("""
            UPDATE employees SET department_id = (SELECT id FROM departments WHERE department_code='PROD')
            WHERE employee_code = 'EMP-STF-1'
        """))
        conn.execute(text("""
            INSERT INTO department_uniform_eligibility (department_id, policy_id, is_eligible)
            SELECT d.id, p.id, TRUE
            FROM departments d, uniform_policies p
            WHERE d.department_code = 'PROD' AND p.policy_name = 'Standard Shirt Policy'
            ON CONFLICT DO NOTHING
        """))

    flask_app = create_app()
    flask_app.config["TESTING"] = True
    flask_app.config["CSRF_ENABLED"] = False
    yield flask_app


@pytest.fixture
def client(app):
    return app.test_client()


def _login(client, email, password):
    return client.post("/login", data={"email": email, "password": password}, follow_redirects=False)


def test_01_nine_garment_sizes_same_product(app, client):
    _login(client, "sup@test.local", "SupervisorPass1!")
    with app.app_context():
        shirt_cat = fetch_records("SELECT id FROM categories WHERE name = 'Shirt'")[0][0]
        sizes = fetch_records(
            "SELECT id, size_label FROM size_options WHERE category_id = :cid AND active = TRUE ORDER BY sort_order",
            {"cid": shirt_cat},
        )
        assert len(sizes) >= 9
        nine_ids = [str(s[0]) for s in sizes[:9]]

    r = client.post("/supervisor/uniforms/add", data={
        "product_code": "HV-SHIRT-01",
        "product_name": "High-Vis Work Shirt",
        "category_id": str(shirt_cat),
        "colour": "Yellow",
        "sku": "HVS",
        "initial_stock": "10",
        "reorder_level": "3",
        "size_option_ids": nine_ids,
    }, follow_redirects=False)
    assert r.status_code == 302

    with app.app_context():
        cnt = fetch_records(
            "SELECT COUNT(*) FROM uniform_variants v JOIN uniform_products p ON p.id=v.product_id WHERE p.product_code='HV-SHIRT-01'"
        )[0][0]
        assert cnt == 9


def test_02_trouser_numeric_waist_sizes(app, client):
    _login(client, "sup@test.local", "SupervisorPass1!")
    with app.app_context():
        cat_id = fetch_records("SELECT id FROM categories WHERE name = 'Trousers'")[0][0]
        waist_sizes = fetch_records(
            "SELECT id, size_label FROM size_options WHERE category_id = :cid AND size_label IN ('28','32','36')",
            {"cid": cat_id},
        )
        assert len(waist_sizes) == 3

    r = client.post("/supervisor/uniforms/add", data={
        "product_code": "TR-CARGO-01",
        "product_name": "FR Cargo Trousers",
        "category_id": str(cat_id),
        "colour": "Navy",
        "sku": "FRC",
        "measurement_info": "32-inch inseam",
        "initial_stock": "8",
        "size_option_ids": [str(s[0]) for s in waist_sizes],
    }, follow_redirects=False)
    assert r.status_code == 302


def test_03_footwear_uk_india_sizes(app, client):
    _login(client, "sup@test.local", "SupervisorPass1!")
    with app.app_context():
        cat_id = fetch_records("SELECT id FROM categories WHERE name = 'Safety Shoes'")[0][0]
        shoe_sizes = fetch_records(
            "SELECT id, size_label FROM size_options WHERE category_id = :cid AND size_label IN ('UK 7','UK 8','UK 9')",
            {"cid": cat_id},
        )
        assert len(shoe_sizes) == 3

    r = client.post("/supervisor/uniforms/add", data={
        "product_code": "SHOE-ST-01",
        "product_name": "Steel Toe Safety Boot",
        "category_id": str(cat_id),
        "colour": "Black",
        "sku": "STB",
        "initial_stock": "5",
        "size_option_ids": [str(s[0]) for s in shoe_sizes],
    }, follow_redirects=False)
    assert r.status_code == 302


def test_04_add_custom_size(app, client):
    _login(client, "sup@test.local", "SupervisorPass1!")
    with app.app_context():
        cat_id = fetch_records("SELECT id FROM categories WHERE name = 'Trousers'")[0][0]

    r = client.post("/supervisor/sizes/add", data={
        "category_id": str(cat_id),
        "size_label": "32x30",
        "sizing_system": "Waist x Inseam",
        "sort_order": "33",
    }, follow_redirects=False)
    assert r.status_code == 302

    with app.app_context():
        row = fetch_records(
            "SELECT id, is_custom FROM size_options WHERE category_id = :cid AND size_label = '32x30'",
            {"cid": cat_id},
        )
        assert len(row) == 1 and row[0][1] is True


def test_05_prevent_duplicate_sku(app, client):
    _login(client, "sup@test.local", "SupervisorPass1!")
    with app.app_context():
        cat_id = fetch_records("SELECT id FROM categories WHERE name = 'Shirt'")[0][0]
        size_id = fetch_records(
            "SELECT id FROM size_options WHERE category_id = :cid AND size_label = 'M'", {"cid": cat_id}
        )[0][0]

    r = client.post("/supervisor/uniforms/add", data={
        "product_code": "DUP-SKU-PROD",
        "product_name": "Duplicate SKU Shirt",
        "category_id": str(cat_id),
        "colour": "Blue",
        "sku": "HVS-M",  # Already created in test_01
        "initial_stock": "5",
        "size_option_ids": [str(size_id)],
    })
    assert r.status_code == 400
    assert b"already exists" in r.data


def test_06_reject_negative_stock(app, client):
    _login(client, "sup@test.local", "SupervisorPass1!")
    with app.app_context():
        cat_id = fetch_records("SELECT id FROM categories WHERE name = 'Gloves'")[0][0]
        size_id = fetch_records(
            "SELECT id FROM size_options WHERE category_id = :cid AND size_label = 'L'", {"cid": cat_id}
        )[0][0]
        vid = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'HVS-M'")[0][0]

    r = client.post("/supervisor/uniforms/add", data={
        "product_code": "NEG-GLOVE",
        "product_name": "Neg Stock Glove",
        "category_id": str(cat_id),
        "sku": "NG-L",
        "initial_stock": "-3",
        "size_option_ids": [str(size_id)],
    })
    assert r.status_code == 400
    assert b"cannot be negative" in r.data

    with app.app_context():
        ok, msg = adjust_variant_stock(vid, -999, "ADJUSTMENT", "Test negative guard", performed_by=1)
        assert not ok and "negative" in msg.lower()


def test_07_08_09_request_validation_guards(app, client):
    _login(client, "staff@test.local", "StaffPass1!")
    with app.app_context():
        vid_m = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'HVS-M'")[0][0]
        # Create an inactive variant
        cat_id = fetch_records("SELECT id FROM categories WHERE name = 'Helmets'")[0][0]
        size_id = fetch_records("SELECT id FROM size_options WHERE category_id = :cid LIMIT 1", {"cid": cat_id})[0][0]

    # Supervisor creates an inactive helmet variant
    _login(client, "sup@test.local", "SupervisorPass1!")
    client.post("/supervisor/uniforms/add", data={
        "product_code": "HELM-INACT",
        "product_name": "Inactive Helmet",
        "category_id": str(cat_id),
        "sku": "HLM-01",
        "initial_stock": "5",
        "active": "0",
        "size_option_ids": [str(size_id)],
    })
    with app.app_context():
        vid_inact = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'HLM-01'")[0][0]

    _login(client, "staff@test.local", "StaffPass1!")

    # Scenario 7: Zero / negative request quantity
    r0 = client.post("/staff/request", data={
        "variant_id": str(vid_m), "quantity_requested": "0", "request_reason": "Test"
    }, follow_redirects=True)
    assert b"at least 1" in r0.data

    rneg = client.post("/staff/request", data={
        "variant_id": str(vid_m), "quantity_requested": "-2", "request_reason": "Test"
    }, follow_redirects=True)
    assert b"at least 1" in rneg.data

    # Scenario 8: Exceeds available stock
    rexc = client.post("/staff/request", data={
        "variant_id": str(vid_m), "quantity_requested": "999", "request_reason": "Test"
    }, follow_redirects=True)
    assert b"exceeds available stock" in rexc.data

    # Scenario 9: Inactive variant
    rinact = client.post("/staff/request", data={
        "variant_id": str(vid_inact), "quantity_requested": "1", "request_reason": "Test"
    }, follow_redirects=True)
    assert b"inactive" in rinact.data


def test_10_11_12_13_14_request_issue_and_isolation(app, client):
    _login(client, "staff@test.local", "StaffPass1!")
    with app.app_context():
        vid_m = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'HVS-M'")[0][0]
        vid_l = fetch_records("SELECT id FROM uniform_variants WHERE sku = 'HVS-L'")[0][0]
        m_before = fetch_records("SELECT on_hand_quantity FROM inventory WHERE variant_id = :v", {"v": vid_m})[0][0]
        l_before = fetch_records("SELECT on_hand_quantity FROM inventory WHERE variant_id = :v", {"v": vid_l})[0][0]

    # Scenario 10: Request exact size M and quantity 2
    r = client.post("/staff/request", data={
        "variant_id": str(vid_m),
        "quantity_requested": "2",
        "request_reason": "Need 2 size M shirts",
    }, follow_redirects=False)
    assert r.status_code == 302

    with app.app_context():
        req_id = fetch_records(
            "SELECT id FROM uniform_requests WHERE variant_id = :v AND status = 'Pending' ORDER BY id DESC LIMIT 1",
            {"v": vid_m},
        )[0][0]

    # Scenario 11: Supervisor approves and issues
    _login(client, "sup@test.local", "SupervisorPass1!")
    assert client.post(f"/supervisor/requests/{req_id}/approve", follow_redirects=False).status_code == 302
    assert client.post(f"/supervisor/uniform-processing/{req_id}/issue", follow_redirects=False).status_code == 302

    with app.app_context():
        m_after = fetch_records("SELECT on_hand_quantity FROM inventory WHERE variant_id = :v", {"v": vid_m})[0][0]
        l_after = fetch_records("SELECT on_hand_quantity FROM inventory WHERE variant_id = :v", {"v": vid_l})[0][0]
        status_after = fetch_records("SELECT status FROM uniform_requests WHERE id = :id", {"id": req_id})[0][0]
        # Scenario 12 & 13: Only size M decreased by 2; size L unchanged
        assert m_after == m_before - 2
        assert l_after == l_before
        assert status_after == "Issued"

    # Scenario 14: Duplicate issue cannot deduct stock twice
    client.post(f"/supervisor/uniform-processing/{req_id}/issue", follow_redirects=False)
    with app.app_context():
        m_still = fetch_records("SELECT on_hand_quantity FROM inventory WHERE variant_id = :v", {"v": vid_m})[0][0]
        assert m_still == m_after


def test_15_16_legacy_login_history_and_reconciliation(app, client):
    # Scenario 15: Existing employee login and legacy history preserved
    r = _login(client, "staff@test.local", "StaffPass1!")
    assert r.status_code == 302 and "/staff/dashboard" in r.headers["Location"]
    hist = client.get("/staff/history")
    assert hist.status_code == 200 and b"Legacy Shirt" in hist.data

    # Scenario 16: Verify stock reconciliation & rollback SQL validity on a temporary schema
    with app.app_context():
        legacy_qty = fetch_records("SELECT SUM(quantity) FROM uniforms")[0][0]
        migrated_legacy_qty = fetch_records(
            "SELECT SUM(inv.on_hand_quantity) FROM inventory inv JOIN uniform_variants v ON v.id=inv.variant_id WHERE v.legacy_uniform_id IS NOT NULL"
        )[0][0]
        assert legacy_qty == migrated_legacy_qty

    eng = _test_engine()
    with eng.begin() as conn:
        # Test rollback + re-migration in an isolated schema
        conn.execute(text("CREATE SCHEMA rollback_test"))
        conn.execute(text("SET search_path TO rollback_test"))
        conn.execute(text(SCHEMA_SQL))
        conn.execute(text(MIGRATION_SQL))
        conn.execute(text(ROLLBACK_SQL))
        remaining = conn.execute(text(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='rollback_test' ORDER BY table_name"
        )).scalars().all()
        assert remaining == ["uniform_history", "uniform_requests", "uniforms", "users"]
        conn.execute(text("DROP SCHEMA rollback_test CASCADE"))


def test_17_catalog_desktop_and_mobile_markup(client):
    _login(client, "staff@test.local", "StaffPass1!")
    r = client.get("/staff/browse-uniforms")
    assert r.status_code == 200
    assert b"High-Vis Work Shirt" in r.data
    assert b"Size Guide" in r.data
    css_dash = (ROOT / "static" / "css" / "dashboard.css").read_text(encoding="utf-8")
    assert "@media (max-width: 820px)" in css_dash


def test_18_unauthorized_users_cannot_modify_inventory(client):
    # Unauthenticated
    client.get("/logout")
    assert client.post("/supervisor/uniforms/add", data={"product_name": "Hack"}).status_code == 302
    assert client.post("/supervisor/sizes/add", data={"size_label": "XX"}).status_code == 302

    # Authenticated Staff Member attempting supervisor actions
    _login(client, "staff@test.local", "StaffPass1!")
    r1 = client.post("/supervisor/uniforms/add", data={"product_name": "Hack"}, follow_redirects=False)
    r2 = client.post("/supervisor/sizes/add", data={"size_label": "XX"}, follow_redirects=False)
    r3 = client.post("/supervisor/uniforms/1/stock", data={"delta": "100", "reason": "Hack"}, follow_redirects=False)
    assert r1.status_code == 302 and "/staff/dashboard" in r1.headers["Location"]
    assert r2.status_code == 302 and "/staff/dashboard" in r2.headers["Location"]
    assert r3.status_code == 302 and "/staff/dashboard" in r3.headers["Location"]
