"""Phase 10 end-to-end HTTP workflow on the ISOLATED local test DB (reuses the Phase 7 fixture)."""
import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from sqlalchemy import text
from tests.test_phase7_acceptance import app, _test_engine  # noqa: F401  (fixture: drops & rebuilds test DB)

PW = "StrongPass123!"


def _tok(c, path):
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', c.get(path).get_data(as_text=True))
    return m.group(1) if m else ""


def _login(app, email):
    c = app.test_client()
    t = _tok(c, "/login?role=admin")
    r = c.post("/login", data={"csrf_token": t, "email": email, "password": PW})
    assert r.status_code == 302, email
    return c


def _q(sql, **p):
    with _test_engine().begin() as conn:
        return conn.execute(text(sql), p).fetchall()


def test_full_workflow(app):
    assert "uniform_distribution_test" in str(app.config["SQLALCHEMY_DATABASE_URI"]) or \
        "uniform_distribution_test" in os.environ.get("POSTGRES_DB", "")
    adm = _login(app, "p7admin@test.local")
    sup = _login(app, "p7sup@test.local")
    dept = _q("SELECT id FROM departments WHERE department_name='Production'")[0][0]
    des = _q("SELECT id FROM designations WHERE designation_name='Operator'")[0][0]
    vm = _q("SELECT id FROM uniform_variants WHERE sku='P7-SHIRT-M'")[0][0]
    vxl = _q("SELECT id FROM uniform_variants WHERE sku='P7-SHIRT-XL'")[0][0]

    # 1. Register a new employee (admin form)
    t = _tok(adm, "/admin/employees/add")
    r = adm.post("/admin/employees/add", data={
        "csrf_token": t, "full_name": "Phase Ten", "email": "p10@test.local", "password": PW,
        "employee_code": "077", "role": "Staff Member", "department_id": dept, "designation_id": des,
        "employment_type": "Permanent"})
    assert r.status_code in (200, 302)
    uid = _q("SELECT user_id FROM employees WHERE employee_code='077'")[0][0]

    # 2. Staff dashboard via new Employee ID (explicit local mode only)
    app.config.update(DEMO_MODE=True, LOCAL_EMPLOYEE_ID_ACCESS=True)
    st = app.test_client()
    r = st.post("/enter/staff", data={"csrf_token": _tok(st, "/enter/staff"), "employee_code": "077"})
    assert r.status_code == 302 and "/staff/dashboard" in r.headers["Location"]
    assert b"Phase Ten" in st.get("/staff/dashboard").data
    assert st.get("/staff/browse-uniforms").status_code == 200

    # Unauthorized role access from the staff session
    assert "/staff/dashboard" in st.get("/admin/dashboard").headers["Location"]
    assert "/staff/dashboard" in st.get("/supervisor/dashboard").headers["Location"]

    inv0 = _q("SELECT on_hand_quantity, reserved_quantity FROM inventory WHERE variant_id=:v", v=vm)[0]

    # 3. Submit a uniform request
    t = _tok(st, "/staff/browse-uniforms")
    r = st.post("/staff/request", data={"csrf_token": t, "variant_id": vm, "quantity_requested": 1,
                                        "request_reason": "New joiner", "idempotency_key": "p10-req-1"})
    assert r.status_code == 302 and "timeline" in r.headers["Location"], r.headers.get("Location")
    rid = _q("SELECT id FROM uniform_requests WHERE user_id=:u ORDER BY id DESC LIMIT 1", u=uid)[0][0]
    # Idempotent resubmission must not create a duplicate
    st.post("/staff/request", data={"csrf_token": t, "variant_id": vm, "quantity_requested": 1,
                                    "request_reason": "New joiner", "idempotency_key": "p10-req-1"})
    assert _q("SELECT COUNT(*) FROM uniform_requests WHERE user_id=:u", u=uid)[0][0] == 1

    # Staff cannot approve
    st.post(f"/supervisor/requests/{rid}/approve", data={"csrf_token": t})
    assert _q("SELECT status FROM uniform_requests WHERE id=:r", r=rid)[0][0] != "Approved"

    # 4. Approve and reserve inventory
    ts = _tok(sup, "/supervisor/requests")
    r = sup.post(f"/supervisor/requests/{rid}/approve", data={"csrf_token": ts})
    assert r.status_code == 302
    assert _q("SELECT status FROM uniform_requests WHERE id=:r", r=rid)[0][0] == "Approved"
    inv1 = _q("SELECT on_hand_quantity, reserved_quantity FROM inventory WHERE variant_id=:v", v=vm)[0]
    assert inv1[1] == inv0[1] + 1 and inv1[0] == inv0[0]

    # 5. Generate QR collection pass
    r = st.post(f"/staff/collection-passes/{rid}/generate", data={"csrf_token": _tok(st, "/staff/collection-passes")})
    assert r.status_code == 200
    raw = re.search(r'id="raw-pass-credential"[^>]*>([^<]+)<', r.get_data(as_text=True)).group(1).strip()

    # 6. Verify QR and complete issuance
    ts = _tok(sup, "/supervisor/qr-distribution")
    assert sup.post("/supervisor/qr-distribution/verify", data={"csrf_token": ts, "credential": raw,
                                                                "issuance_method": "MANUAL_CODE"}).status_code == 200
    assert sup.post("/supervisor/qr-distribution/confirm", data={"csrf_token": ts, "credential": raw,
                                                                 "issuance_method": "MANUAL_CODE"}).status_code == 200
    # Duplicate issuance rejected
    assert sup.post("/supervisor/qr-distribution/confirm", data={"csrf_token": ts, "credential": raw,
                                                                 "issuance_method": "MANUAL_CODE"}).status_code == 400

    # 7. Inventory, entitlement, notifications, audit
    assert _q("SELECT status FROM uniform_requests WHERE id=:r", r=rid)[0][0] in ("Issued", "Completed")
    inv2 = _q("SELECT on_hand_quantity, reserved_quantity FROM inventory WHERE variant_id=:v", v=vm)[0]
    assert inv2[0] == inv0[0] - 1 and inv2[1] == inv0[1]
    assert _q("""SELECT COUNT(*) FROM entitlement_transactions t JOIN employee_entitlements e ON e.id=t.entitlement_id
                 JOIN employees em ON em.id=e.employee_id WHERE em.user_id=:u""", u=uid)[0][0] >= 1
    assert _q("SELECT COUNT(*) FROM notifications WHERE recipient_user_id=:u", u=uid)[0][0] >= 1
    assert _q("SELECT COUNT(*) FROM audit_logs")[0][0] > 0
    assert st.get(f"/staff/receipts/{rid}").status_code == 200

    # Cancellation of a second pending request
    t = _tok(st, "/staff/browse-uniforms")
    st.post("/staff/request", data={"csrf_token": t, "variant_id": vm, "quantity_requested": 1,
                                    "request_reason": "Spare", "idempotency_key": "p10-req-2"})
    rid2 = _q("SELECT id FROM uniform_requests WHERE user_id=:u ORDER BY id DESC LIMIT 1", u=uid)[0][0]
    assert rid2 != rid
    st.post(f"/staff/requests/{rid2}/cancel", data={"csrf_token": t})
    assert _q("SELECT status FROM uniform_requests WHERE id=:r", r=rid2)[0][0] == "Cancelled"

    # Insufficient stock: XL has 0 on hand; nothing may be reserved
    st.post("/staff/request", data={"csrf_token": t, "variant_id": vxl, "quantity_requested": 1,
                                    "request_reason": "XL", "idempotency_key": "p10-req-3"})
    rx = _q("SELECT id FROM uniform_requests WHERE user_id=:u AND variant_id=:v", u=uid, v=vxl)
    if rx:
        sup.post(f"/supervisor/requests/{rx[0][0]}/approve", data={"csrf_token": ts})
        assert _q("SELECT status FROM uniform_requests WHERE id=:r", r=rx[0][0])[0][0] != "Approved"
    assert _q("SELECT reserved_quantity FROM inventory WHERE variant_id=:v", v=vxl)[0][0] == 0

    # Inactive employee: session ends and the ID is refused
    _q("UPDATE employees SET employment_status='Inactive' WHERE user_id=:u RETURNING id", u=uid)
    assert "/login" in st.get("/staff/dashboard").headers["Location"]
    st2 = app.test_client()
    assert st2.post("/enter/staff", data={"csrf_token": _tok(st2, "/enter/staff"),
                                                "employee_code": "077"}).status_code == 400

    # Local access cannot work off-loopback or with the flag off
    r = st2.post("/enter/staff", data={"csrf_token": _tok(st2, "/enter/staff"), "employee_code": "EMP-P71"},
                 environ_base={"REMOTE_ADDR": "203.0.113.9"}, headers={"Host": "unitrack.onrender.com"})
    assert r.status_code in (302, 400) and "/staff/dashboard" not in r.headers.get("Location", "")
    r = st2.post("/enter/staff", data={"csrf_token": _tok(st2, "/enter/staff"), "employee_code": "EMP-P71"},
                 environ_base={"REMOTE_ADDR": "203.0.113.9"})
    assert r.status_code == 302 and "/login" in r.headers["Location"]  # remote client: handed to admin sign-in
    with st2.session_transaction() as sess:
        assert "user_id" not in sess
    app.config.update(DEMO_MODE=False, LOCAL_EMPLOYEE_ID_ACCESS=False)


def test_production_flag_blocked(app, monkeypatch):
    # Even with the flag forced on and a loopback request, a Render (production) host refuses real IDs.
    app.config.update(DEMO_MODE=True, LOCAL_EMPLOYEE_ID_ACCESS=True)
    monkeypatch.setenv("RENDER", "true")
    try:
        c = app.test_client()
        tok = _tok(c, "/login?role=admin")
        r = c.post("/enter/staff", data={"csrf_token": tok, "employee_code": "EMP-P71"})
        assert r.status_code == 302 and "/login" in r.headers["Location"]
        with c.session_transaction() as sess:
            assert "user_id" not in sess
        monkeypatch.delenv("RENDER")
        r = c.post("/enter/staff", data={"csrf_token": tok, "employee_code": "EMP-P71"})
        assert r.status_code == 302 and "/staff/dashboard" in r.headers["Location"]  # control: genuine local mode
    finally:
        app.config.update(DEMO_MODE=False, LOCAL_EMPLOYEE_ID_ACCESS=False)
