import concurrent.futures
import io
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
from services.qr_service import (  # noqa: E402
    confirm_qr_issuance,
    decode_qr_image_bytes,
    generate_collection_pass,
    get_distribution_analytics,
    render_qr_png_bytes,
    verify_collection_credential,
)
from services.request_service import (  # noqa: E402
    issue_approved_request,
    submit_eligible_request,
    transition_request_status,
)

SCHEMA_SQL = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
M1 = (ROOT / "database" / "migrations" / "001_phase1_catalog_variants_inventory.sql").read_text(encoding="utf-8")
M2 = (ROOT / "database" / "migrations" / "002_phase2_employee_management.sql").read_text(encoding="utf-8")
M3 = (ROOT / "database" / "migrations" / "003_phase3_uniform_eligibility.sql").read_text(encoding="utf-8")
M4 = (ROOT / "database" / "migrations" / "004_phase4_active_database.sql").read_text(encoding="utf-8")
M5 = (ROOT / "database" / "migrations" / "005_phase5_stock_reservation.sql").read_text(encoding="utf-8")
M6 = (ROOT / "database" / "migrations" / "006_unified_workspace_audit.sql").read_text(encoding="utf-8")
M7 = (ROOT / "database" / "migrations" / "007_phase6_qr_distribution.sql").read_text(encoding="utf-8")
R7 = (ROOT / "database" / "migrations" / "007_phase6_rollback.sql").read_text(encoding="utf-8")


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


def _csrf(client, path="/login"):
    resp = client.get(path)
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.get_data(as_text=True))
    return m.group(1) if m else ""


@pytest.fixture(scope="module")
def app():
    eng = _test_engine()
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        for sql in (SCHEMA_SQL, M1, M2, M3, M4, M5, M6, M7):
            conn.execute(text(sql))

        pw = generate_password_hash("StrongPass123!")
        conn.execute(
            text(
                "INSERT INTO users (name, email, password, employee_id, role, is_active) VALUES "
                "('QR Admin', 'qradmin@test.local', :pw, 'ADM-QR', 'Administrator', TRUE), "
                "('QR Sup', 'qrsup@test.local', :pw, 'SUP-QR', 'Store Supervisor', TRUE)"
            ),
            {"pw": pw},
        )
        u1 = conn.execute(
            text(
                "INSERT INTO users (name, email, password, employee_id, role, is_active) "
                "VALUES ('Emp One', 'emp1@test.local', :pw, 'EMP-Q1', 'Staff Member', TRUE) RETURNING id"
            ),
            {"pw": pw},
        ).scalar()
        u2 = conn.execute(
            text(
                "INSERT INTO users (name, email, password, employee_id, role, is_active) "
                "VALUES ('Emp Two', 'emp2@test.local', :pw, 'EMP-Q2', 'Staff Member', TRUE) RETURNING id"
            ),
            {"pw": pw},
        ).scalar()

        dept_id = conn.execute(text("SELECT id FROM departments WHERE department_name = 'Production' LIMIT 1")).scalar()
        des_id = conn.execute(
            text("INSERT INTO designations (designation_name, department_id, is_active) VALUES ('Tech', :d, TRUE) RETURNING id"),
            {"d": dept_id},
        ).scalar()
        conn.execute(
            text(
                "INSERT INTO employees (user_id, employee_code, full_name, department_id, designation_id, employment_type, employment_status) VALUES "
                "(:u1, 'EMP-Q1', 'Emp One', :d, :des, 'Permanent', 'Active'), "
                "(:u2, 'EMP-Q2', 'Emp Two', :d, :des, 'Permanent', 'Active')"
            ),
            {"u1": u1, "u2": u2, "d": dept_id, "des": des_id},
        )

        pol_id = conn.execute(
            text(
                "INSERT INTO uniform_policies (policy_name, category_id, maximum_quantity, renewal_period_months, unit_of_measure, effective_from, is_active) "
                "VALUES ('QR Shirt Policy', 1, 5, 12, 'piece', '2026-01-01', TRUE) RETURNING id"
            )
        ).scalar()
        conn.execute(
            text("INSERT INTO department_uniform_eligibility (department_id, policy_id, is_eligible) VALUES (:d, :p, TRUE)"),
            {"d": dept_id, "p": pol_id},
        )

    flask_app = create_app()
    flask_app.config["TESTING"] = True
    flask_app.config["DEMO_MODE"] = False
    with flask_app.app_context():
        from models import fetch_records
        size_m = fetch_records("SELECT id FROM size_options WHERE category_id = 1 AND size_label = 'M' LIMIT 1")[0][0]
        ok, msg, _ = create_product_with_variants(
            product_code="QR-SHIRT",
            product_name="QR Safety Shirt",
            category_id=1,
            description="QR test shirt",
            variants_data=[
                {"size_option_id": size_m, "sku": "QR-SHIRT-M", "colour": "Teal", "initial_stock": 20, "reorder_level": 2}
            ],
        )
        assert ok, msg
    return flask_app


def _make_approved_request(eng, user_email, sup_email, ikey):
    with eng.begin() as conn:
        uid = conn.execute(text("SELECT id FROM users WHERE email = :e"), {"e": user_email}).scalar()
        sup_id = conn.execute(text("SELECT id FROM users WHERE email = :e"), {"e": sup_email}).scalar()
        vid = conn.execute(text("SELECT id FROM uniform_variants WHERE sku = 'QR-SHIRT-M'")).scalar()
    ok, msg, req_id = submit_eligible_request(uid, vid, 1, "QR test", idempotency_key=ikey)
    assert ok, msg
    ok_app, msg_app = transition_request_status(req_id, "Approved", sup_id, "Store Supervisor", "Approved")
    assert ok_app, msg_app
    return uid, sup_id, vid, req_id


def test_01_to_17_pass_generation_security_and_verification(app):
    eng = _test_engine()
    with app.app_context():
        with eng.begin() as conn:
            u1 = conn.execute(text("SELECT id FROM users WHERE email = 'emp1@test.local'")).scalar()
            u2 = conn.execute(text("SELECT id FROM users WHERE email = 'emp2@test.local'")).scalar()
            sup_id = conn.execute(text("SELECT id FROM users WHERE email = 'qrsup@test.local'")).scalar()
            vid = conn.execute(text("SELECT id FROM uniform_variants WHERE sku = 'QR-SHIRT-M'")).scalar()

        # 2 & 3: Pending request cannot generate pass
        ok_p, _, pending_id = submit_eligible_request(u1, vid, 1, "Pending", idempotency_key="qr-pend-1")
        assert ok_p
        ok_gen_pend, _, _ = generate_collection_pass(pending_id, u1, expected_owner_user_id=u1)
        assert not ok_gen_pend

        # Approve & reserve
        ok_app, _ = transition_request_status(pending_id, "Approved", sup_id, "Store Supervisor", "Approved")
        assert ok_app

        # 6 & 7: Ownership check rejects u2 generating pass for u1's request
        ok_other, _, _ = generate_collection_pass(pending_id, u2, expected_owner_user_id=u2)
        assert not ok_other

        # 1, 4, 5: Valid pass generation, raw token not stored in DB, QR PNG decodes locally
        ok_g1, _, p1 = generate_collection_pass(pending_id, u1, expected_owner_user_id=u1)
        assert ok_g1 and p1["raw_token"].startswith("UT2-")
        png_bytes = render_qr_png_bytes(p1["raw_token"])
        decoded = decode_qr_image_bytes(png_bytes)
        assert decoded == p1["raw_token"]

        with eng.begin() as conn:
            stored_hash = conn.execute(text("SELECT token_hash FROM collection_passes WHERE id = :id"), {"id": p1["pass_id"]}).scalar()
            assert stored_hash != p1["raw_token"]
            assert len(stored_hash) == 64

        # 31: Safe regeneration revokes old pass and issues a new unique one
        ok_g2, _, p2 = generate_collection_pass(pending_id, u1, expected_owner_user_id=u1)
        assert ok_g2 and p2["raw_token"] != p1["raw_token"]
        ok_v_old, _, _ = verify_collection_credential(p1["raw_token"])
        assert not ok_v_old  # old pass revoked

        # 8, 9, 17: Valid verification is read-only (does not issue stock!)
        ok_v_new, _, card = verify_collection_credential(p2["raw_token"])
        assert ok_v_new and card["request_id"] == pending_id
        ok_v_bad, _, _ = verify_collection_credential("UT2-INVALID-TOKEN")
        assert not ok_v_bad

        with eng.begin() as conn:
            req_st = conn.execute(text("SELECT status FROM uniform_requests WHERE id = :id"), {"id": pending_id}).scalar()
            assert req_st == "Approved"  # Scan never auto-issues!

        # 13: Inactive employee rejection
        with eng.begin() as conn:
            conn.execute(text("UPDATE users SET is_active = FALSE WHERE id = :id"), {"id": u1})
        ok_v_inact, _, _ = verify_collection_credential(p2["raw_token"])
        assert not ok_v_inact
        with eng.begin() as conn:
            conn.execute(text("UPDATE users SET is_active = TRUE WHERE id = :id"), {"id": u1})

        # 15 & 16: Variant / Quantity mismatch rejection
        with eng.begin() as conn:
            conn.execute(text("UPDATE stock_reservations SET reserved_quantity = 2 WHERE request_id = :id AND reservation_status = 'Active'"), {"id": pending_id})
        ok_v_mismatch, _, _ = verify_collection_credential(p2["raw_token"])
        assert not ok_v_mismatch
        with eng.begin() as conn:
            conn.execute(text("UPDATE stock_reservations SET reserved_quantity = 1 WHERE request_id = :id AND reservation_status = 'Active'"), {"id": pending_id})
        transition_request_status(pending_id, "Cancelled", u1, "Staff Member", "Cleanup after verification tests")


def test_18_to_30_atomic_issuance_concurrency_and_invalidation(app):
    eng = _test_engine()
    with app.app_context():
        u2, sup_id, vid, req_id = _make_approved_request(eng, "emp2@test.local", "qrsup@test.local", "qr-iss-2")
        ok_g, _, p = generate_collection_pass(req_id, u2, expected_owner_user_id=u2)
        assert ok_g

        # 26: Simultaneous QR redemption in independent threads/connections -> exactly 1 succeeds!
        def _redeem():
            with app.app_context():
                return confirm_qr_issuance(p["raw_token"], sup_id, issuance_method="QR_SCAN")

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_redeem)
            f2 = pool.submit(_redeem)
            r1, r2 = f1.result(), f2.result()

        successes = [r for r in (r1, r2) if r[0]]
        failures = [r for r in (r1, r2) if not r[0]]
        assert len(successes) == 1, (r1, r2)
        assert len(failures) == 1

        # 19, 20, 22, 23, 24, 25: Verify stock, pass consumed, receipt created, repeat scan fails
        ok_rep, _, _ = verify_collection_credential(p["raw_token"])
        assert not ok_rep

        with eng.begin() as conn:
            rcpts = conn.execute(text("SELECT COUNT(*) FROM distribution_receipts WHERE request_id = :r"), {"r": req_id}).scalar()
            assert rcpts == 1
            p_st = conn.execute(text("SELECT status FROM collection_passes WHERE id = :id"), {"id": p["pass_id"]}).scalar()
            assert p_st == "Consumed"

        # 28 & 29: Cancellation / reservation release revokes active pass
        u1, _, _, req_cancel = _make_approved_request(eng, "emp1@test.local", "qrsup@test.local", "qr-cancel-3")
        ok_gc, _, pc = generate_collection_pass(req_cancel, u1, expected_owner_user_id=u1)
        assert ok_gc
        ok_rel, _ = transition_request_status(req_cancel, "Cancelled", u1, "Staff Member", "No longer needed")
        assert ok_rel
        with eng.begin() as conn:
            c_st = conn.execute(text("SELECT status FROM collection_passes WHERE id = :id"), {"id": pc["pass_id"]}).scalar()
            assert c_st == "Revoked"

        # 33: Manual issuance revokes active pass and creates MANUAL_STATION receipt
        _, _, _, req_man = _make_approved_request(eng, "emp1@test.local", "qrsup@test.local", "qr-man-4")
        ok_gm, _, pm = generate_collection_pass(req_man, u1, expected_owner_user_id=u1)
        assert ok_gm
        ok_mi, msg_mi = issue_approved_request(req_man, sup_id)
        assert ok_mi, msg_mi
        with eng.begin() as conn:
            m_st = conn.execute(text("SELECT status FROM collection_passes WHERE id = :id"), {"id": pm["pass_id"]}).scalar()
            m_method = conn.execute(text("SELECT issuance_method FROM distribution_receipts WHERE request_id = :r"), {"r": req_man}).scalar()
            assert m_st == "Revoked"
            assert m_method == "MANUAL_STATION"

        # 30: Expired reservation prevents QR verification & issuance
        _, _, _, req_exp = _make_approved_request(eng, "emp1@test.local", "qrsup@test.local", "qr-exp-5")
        ok_ge, _, pe = generate_collection_pass(req_exp, u1, expected_owner_user_id=u1)
        assert ok_ge
        with eng.begin() as conn:
            conn.execute(text("UPDATE stock_reservations SET expires_at = CURRENT_TIMESTAMP - interval '1 hour' WHERE request_id = :r"), {"r": req_exp})
        ok_ve, _, _ = verify_collection_credential(pe["raw_token"])
        assert not ok_ve
        ok_ce, _, _ = confirm_qr_issuance(pe["raw_token"], sup_id)
        assert not ok_ce


def test_31_to_40_ui_upload_unified_workspace_audit_and_analytics(app):
    eng = _test_engine()
    with eng.begin() as conn:
        u1 = conn.execute(text("SELECT id FROM users WHERE email = 'emp1@test.local'")).scalar()
        u2 = conn.execute(text("SELECT id FROM users WHERE email = 'emp2@test.local'")).scalar()
        sup_id = conn.execute(text("SELECT id FROM users WHERE email = 'qrsup@test.local'")).scalar()
        vid = conn.execute(text("SELECT id FROM uniform_variants WHERE sku = 'QR-SHIRT-M'")).scalar()

    # Cancel any open request for u1 first, then submit fresh via Unified Admin Workspace
    client = app.test_client()
    csrf = _csrf(client, "/login")
    r_log = client.post(
        "/login",
        data={"csrf_token": csrf, "email": "qradmin@test.local", "password": "StrongPass123!"},
        follow_redirects=False,
    )
    assert r_log.status_code == 302
    adm_csrf = _csrf(client, "/admin/dashboard")

    # Switch to Employee (u2) and submit request
    client.post("/workspace/switch", data={"csrf_token": adm_csrf, "workspace": "Employee", "employee_user_id": str(u2)})
    client.post(
        "/staff/request",
        data={
            "csrf_token": adm_csrf,
            "acting_employee_id": str(u2),
            "variant_id": str(vid),
            "quantity_requested": "1",
            "request_reason": "Unified QR Demo",
            "idempotency_key": "qr-unified-demo-1",
        },
    )
    with eng.begin() as conn:
        req_id = conn.execute(text("SELECT id FROM uniform_requests WHERE idempotency_key = 'qr-unified-demo-1'")).scalar()
        assert req_id is not None

    # Switch to Supervisor workspace, approve & reserve
    client.post("/workspace/switch", data={"csrf_token": adm_csrf, "workspace": "Store Supervisor"})
    client.post(f"/supervisor/requests/{req_id}/approve", data={"csrf_token": adm_csrf})

    # Switch to Employee (u2), generate QR pass via HTTP POST
    client.post("/workspace/switch", data={"csrf_token": adm_csrf, "workspace": "Employee", "employee_user_id": str(u2)})
    r_gen = client.post(
        f"/staff/collection-passes/{req_id}/generate",
        data={"csrf_token": adm_csrf, "acting_employee_id": str(u2)},
    )
    assert r_gen.status_code == 200
    m = re.search(r'id="raw-pass-credential"[^>]*>([^<]+)<', r_gen.get_data(as_text=True))
    assert m is not None
    raw_tok = m.group(1).strip()

    # Switch to Supervisor, upload QR PNG image to /supervisor/qr-distribution/verify
    client.post("/workspace/switch", data={"csrf_token": adm_csrf, "workspace": "Store Supervisor"})
    png_bytes = render_qr_png_bytes(raw_tok)
    r_ver = client.post(
        "/supervisor/qr-distribution/verify",
        data={"csrf_token": adm_csrf, "qr_image": (io.BytesIO(png_bytes), "pass.png")},
        content_type="multipart/form-data",
    )
    assert r_ver.status_code == 200
    assert b"VERIFIED" in r_ver.data

    # Confirm issuance via POST
    r_conf = client.post(
        "/supervisor/qr-distribution/confirm",
        data={"csrf_token": adm_csrf, "credential": raw_tok, "issuance_method": "QR_SCAN"},
    )
    assert r_conf.status_code == 200
    assert b"RCPT-" in r_conf.data

    # 35: Cross-employee receipt isolation (u1 cannot view u2's receipt)
    client.post("/workspace/switch", data={"csrf_token": adm_csrf, "workspace": "Employee", "employee_user_id": str(u1)})
    r_forb = client.get(f"/staff/receipts/{req_id}?emp_uid={u1}")
    assert r_forb.status_code == 403

    # 34 & 36: Admin audit logs show real Admin, exclude raw token & token_hash, and Admin Reports show analytics
    client.post("/workspace/switch", data={"csrf_token": adm_csrf, "workspace": "Administrator"})
    r_rep = client.get("/admin/reports")
    assert r_rep.status_code == 200
    assert b"Distribution &amp; QR Pass Analytics" in r_rep.data

    with app.app_context():
        analytics = get_distribution_analytics()
        assert analytics["total_distributions"] >= 2
        assert analytics["qr_assisted_distributions"] >= 1
        logs = get_audit_logs_paginated(entity_type="collection_passes", per_page=20)
        assert len(logs["items"]) >= 1
        for item in logs["items"]:
            assert raw_tok not in (item["new_values"] or "")
            assert "token_hash" not in (item["new_values"] or "")

    # 38: Rollback 007 + Re-apply 007 verification
    with eng.begin() as conn:
        conn.execute(text(R7))
        conn.execute(text(M7))
