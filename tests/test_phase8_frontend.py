import os
import pathlib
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

SCHEMA_SQL = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
M1 = (ROOT / "database" / "migrations" / "001_phase1_catalog_variants_inventory.sql").read_text(encoding="utf-8")
M2 = (ROOT / "database" / "migrations" / "002_phase2_employee_management.sql").read_text(encoding="utf-8")
M3 = (ROOT / "database" / "migrations" / "003_phase3_uniform_eligibility.sql").read_text(encoding="utf-8")
M4 = (ROOT / "database" / "migrations" / "004_phase4_active_database.sql").read_text(encoding="utf-8")
M5 = (ROOT / "database" / "migrations" / "005_phase5_stock_reservation.sql").read_text(encoding="utf-8")
M6 = (ROOT / "database" / "migrations" / "006_unified_workspace_audit.sql").read_text(encoding="utf-8")
M7 = (ROOT / "database" / "migrations" / "007_phase6_qr_distribution.sql").read_text(encoding="utf-8")
M8 = (ROOT / "database" / "migrations" / "008_phase7_procurement_returns.sql").read_text(encoding="utf-8")


def _test_engine():
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    return create_engine(
        URL.create(
            drivername="postgresql+psycopg",
            username=os.getenv("POSTGRES_USER", "postgres"),
            password=os.getenv("POSTGRES_PASSWORD", ""),
            host=os.getenv("POSTGRES_HOST", "localhost"),
            port=int(os.getenv("POSTGRES_PORT", "5001")),
            database="uniform_distribution_test",
        )
    )


@pytest.fixture(scope="module")
def app():
    eng = _test_engine()
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        for sql in (SCHEMA_SQL, M1, M2, M3, M4, M5, M6, M7, M8):
            conn.execute(text(sql))

        pw = generate_password_hash("StrongPass123!")
        conn.execute(
            text(
                "INSERT INTO users (name, email, password, employee_id, role, is_active) VALUES "
                "('UI Admin', 'uiadmin@test.local', :pw, 'ADM-UI', 'Administrator', TRUE), "
                "('UI Sup', 'uisup@test.local', :pw, 'SUP-UI', 'Store Supervisor', TRUE)"
            ),
            {"pw": pw},
        )
        u1 = conn.execute(
            text(
                "INSERT INTO users (name, email, password, employee_id, role, is_active) "
                "VALUES ('UI Staff', 'uistaff@test.local', :pw, 'EMP-UI1', 'Staff Member', TRUE) RETURNING id"
            ),
            {"pw": pw},
        ).scalar()
        dept_id = conn.execute(text("SELECT id FROM departments WHERE department_name = 'Production' LIMIT 1")).scalar()
        des_id = conn.execute(
            text("INSERT INTO designations (designation_name, department_id, is_active) VALUES ('Operator', :d, TRUE) RETURNING id"),
            {"d": dept_id},
        ).scalar()
        conn.execute(
            text(
                "INSERT INTO employees (user_id, employee_code, full_name, department_id, designation_id, employment_type, employment_status) "
                "VALUES (:u1, 'EMP-UI1', 'UI Staff', :d, :des, 'Permanent', 'Active')"
            ),
            {"u1": u1, "d": dept_id, "des": des_id},
        )

    flask_app = create_app()
    flask_app.config["TESTING"] = True
    flask_app.config["DEMO_MODE"] = True
    with flask_app.app_context():
        from models import fetch_records
        sm = fetch_records("SELECT id FROM size_options WHERE category_id = 1 AND size_label = 'M' LIMIT 1")[0][0]
        create_product_with_variants(
            product_code="UI-SHIRT",
            product_name="Industrial Work Shirt",
            category_id=1,
            description="Navy industrial shirt",
            variants_data=[{"size_option_id": sm, "sku": "UI-SHIRT-M", "colour": "Navy", "initial_stock": 12, "reorder_level": 3}],
        )
    return flask_app


def test_phase8_branding_assets_and_all_routes(app):
    # Verify static assets exist
    for rel in (
        "static/css/erp_system.css",
        "static/js/erp_ui.js",
        "static/images/logo-unitrack.svg",
        "static/images/favicon.svg",
        "static/images/workspaces/admin_office.webp",
        "static/images/workspaces/store_manager.webp",
        "static/images/workspaces/staff_worker.webp",
        "static/images/catalog/shirt.webp",
        "static/images/catalog/shoes.webp",
        "static/images/catalog/ppe_kit.webp",
        "static/images/catalog/trousers.svg",
        "static/images/catalog/fallback.svg",
    ):
        assert (ROOT / rel).exists(), f"Missing asset {rel}"

    client = app.test_client()

    # Landing & auth entry pages
    for path in ("/workspaces", "/login?role=admin", "/demo/supervisor", "/demo/staff/select"):
        r = client.get(path)
        assert r.status_code == 200
        assert b"UniTrack 2.0" in r.data

    # Authenticated Administrator across all Admin, Store Manager, and Staff routes
    eng = _test_engine()
    with eng.begin() as conn:
        adm_id = conn.execute(text("SELECT id FROM users WHERE email='uiadmin@test.local'")).scalar()
        staff_id = conn.execute(text("SELECT id FROM users WHERE email='uistaff@test.local'")).scalar()

    with client.session_transaction() as sess:
        sess["user_id"] = adm_id
        sess["user_name"] = "UI Admin"
        sess["role"] = "Administrator"
        sess["demo_employee_user_id"] = staff_id

    routes = [
        "/admin/dashboard", "/admin/employees", "/admin/departments", "/admin/designations",
        "/admin/policies", "/admin/exceptions", "/admin/suppliers", "/admin/procurement",
        "/admin/reports", "/admin/audit-logs", "/admin/users",
        "/supervisor/dashboard", "/supervisor/uniforms", "/supervisor/sizes", "/supervisor/requests",
        "/supervisor/reservations", "/supervisor/qr-distribution", "/supervisor/uniform-processing",
        "/supervisor/procurement", "/supervisor/returns-exchanges", "/supervisor/history",
        "/supervisor/approvals", "/supervisor/exceptions", "/supervisor/policies",
        "/staff/dashboard", "/staff/browse-uniforms", "/staff/my-requests", "/staff/collection-passes",
        "/staff/returns-exchanges", "/staff/exceptions", "/staff/history", "/staff/notifications", "/staff/profile",
    ]
    for route in routes:
        resp = client.get(route)
        assert resp.status_code == 200, f"Route {route} returned {resp.status_code}"
        assert b"erp_system.css" in resp.data
        assert b"erp_ui.js" in resp.data

    # Verify landing page uses role-specific workspace photography
    r_ws = client.get("/workspaces")
    assert b"workspaces/admin_office.webp" in r_ws.data
    assert b"workspaces/store_manager.webp" in r_ws.data
    assert b"workspaces/staff_worker.webp" in r_ws.data

    # Verify catalog still uses optimized WebP product images and lazy loading
    r_cat = client.get("/staff/browse-uniforms")
    assert b"shirt.webp" in r_cat.data
    assert b'loading="lazy"' in r_cat.data
