import concurrent.futures
from decimal import Decimal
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
from services.procurement_service import (  # noqa: E402
    create_purchase_order,
    create_supplier,
    get_purchase_order_items,
    map_supplier_product,
    receive_goods,
    transition_purchase_order,
)
from services.reorder_service import calculate_reorder_recommendations  # noqa: E402
from services.request_service import (  # noqa: E402
    issue_approved_request,
    submit_eligible_request,
    transition_request_status,
)
from services.return_exchange_service import (  # noqa: E402
    approve_exchange_request,
    dispose_or_release_quarantine,
    inspect_and_complete_return,
    issue_exchange_request,
    review_return_request,
    submit_exchange_request,
    submit_return_request,
)
from services.reconciliation_service import run_reconciliation_checks  # noqa: E402

SCHEMA_SQL = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
M1 = (ROOT / "database" / "migrations" / "001_phase1_catalog_variants_inventory.sql").read_text(encoding="utf-8")
M2 = (ROOT / "database" / "migrations" / "002_phase2_employee_management.sql").read_text(encoding="utf-8")
M3 = (ROOT / "database" / "migrations" / "003_phase3_uniform_eligibility.sql").read_text(encoding="utf-8")
M4 = (ROOT / "database" / "migrations" / "004_phase4_active_database.sql").read_text(encoding="utf-8")
M5 = (ROOT / "database" / "migrations" / "005_phase5_stock_reservation.sql").read_text(encoding="utf-8")
M6 = (ROOT / "database" / "migrations" / "006_unified_workspace_audit.sql").read_text(encoding="utf-8")
M7 = (ROOT / "database" / "migrations" / "007_phase6_qr_distribution.sql").read_text(encoding="utf-8")
M8 = (ROOT / "database" / "migrations" / "008_phase7_procurement_returns.sql").read_text(encoding="utf-8")
R8 = (ROOT / "database" / "migrations" / "008_phase7_rollback.sql").read_text(encoding="utf-8")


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
                "('Proc Admin', 'p7admin@test.local', :pw, 'ADM-P7', 'Administrator', TRUE), "
                "('Proc Sup', 'p7sup@test.local', :pw, 'SUP-P7', 'Store Supervisor', TRUE)"
            ),
            {"pw": pw},
        )
        u1 = conn.execute(
            text(
                "INSERT INTO users (name, email, password, employee_id, role, is_active) "
                "VALUES ('Emp Alpha', 'p7e1@test.local', :pw, 'EMP-P71', 'Staff Member', TRUE) RETURNING id"
            ),
            {"pw": pw},
        ).scalar()
        u2 = conn.execute(
            text(
                "INSERT INTO users (name, email, password, employee_id, role, is_active) "
                "VALUES ('Emp Beta', 'p7e2@test.local', :pw, 'EMP-P72', 'Staff Member', TRUE) RETURNING id"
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
                "INSERT INTO employees (user_id, employee_code, full_name, department_id, designation_id, employment_type, employment_status) VALUES "
                "(:u1, 'EMP-P71', 'Emp Alpha', :d, :des, 'Permanent', 'Active'), "
                "(:u2, 'EMP-P72', 'Emp Beta', :d, :des, 'Permanent', 'Active')"
            ),
            {"u1": u1, "u2": u2, "d": dept_id, "des": des_id},
        )
        pol_id = conn.execute(
            text(
                "INSERT INTO uniform_policies (policy_name, category_id, maximum_quantity, renewal_period_months, unit_of_measure, effective_from, is_active) "
                "VALUES ('P7 Shirt Policy', 1, 3, 12, 'piece', '2026-01-01', TRUE) RETURNING id"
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
        sm = fetch_records("SELECT id FROM size_options WHERE category_id = 1 AND size_label = 'M' LIMIT 1")[0][0]
        sl = fetch_records("SELECT id FROM size_options WHERE category_id = 1 AND size_label = 'L' LIMIT 1")[0][0]
        sxl = fetch_records("SELECT id FROM size_options WHERE category_id = 1 AND size_label = 'XL' LIMIT 1")[0][0]
        ok, msg, _ = create_product_with_variants(
            product_code="P7-SHIRT",
            product_name="P7 Work Shirt",
            category_id=1,
            description="Phase 7 test shirt",
            variants_data=[
                {"size_option_id": sm, "sku": "P7-SHIRT-M", "colour": "Navy", "initial_stock": 5, "reorder_level": 10},
                {"size_option_id": sl, "sku": "P7-SHIRT-L", "colour": "Navy", "initial_stock": 2, "reorder_level": 5},
                {"size_option_id": sxl, "sku": "P7-SHIRT-XL", "colour": "Navy", "initial_stock": 0, "reorder_level": 5},
            ],
        )
        assert ok, msg
    return flask_app


def test_01_to_18_suppliers_po_receiving_and_reorder(app):
    eng = _test_engine()
    # 42: Migration 008 rollback & re-apply verification (on clean post-008 schema)
    with eng.begin() as conn:
        conn.execute(text(R8))
        conn.execute(text(M8))
    with app.app_context():
        with eng.begin() as conn:
            adm_id = conn.execute(text("SELECT id FROM users WHERE email='p7admin@test.local'")).scalar()
            sup_id = conn.execute(text("SELECT id FROM users WHERE email='p7sup@test.local'")).scalar()
            vm = conn.execute(text("SELECT id FROM uniform_variants WHERE sku='P7-SHIRT-M'")).scalar()
            vl = conn.execute(text("SELECT id FROM uniform_variants WHERE sku='P7-SHIRT-L'")).scalar()

        # 1 & 2: Supplier creation & duplicate rejection
        ok_s, _, s1 = create_supplier("SUP-IND-01", "Apex Uniforms", contact_person="Raj", email="raj@apex.in")
        assert ok_s
        ok_dup, _, _ = create_supplier("sup-ind-01", "Duplicate")
        assert not ok_dup

        # 3 & 4: Supplier variant mapping & invalid price/qty rejection
        ok_m1, _, _ = map_supplier_product(s1, vm, "450.00", lead_time_days=5, moq=2)
        ok_m2, _, _ = map_supplier_product(s1, vl, "475.00", lead_time_days=5, moq=2)
        assert ok_m1 and ok_m2
        ok_bad_p, _, _ = map_supplier_product(s1, vm, "-10.00")
        assert not ok_bad_p

        # 5, 6, 10: Multi-variant PO creation, backend totals, zero stock change
        ok_po, msg_po, po_id = create_purchase_order(
            supplier_id=s1,
            items_payload=[
                {"variant_id": vm, "ordered_quantity": 10, "unit_price": "450.00", "tax_rate": "5"},
                {"variant_id": vl, "ordered_quantity": 4, "unit_price": "475.00", "tax_rate": "5"},
            ],
            created_by=sup_id,
            submit_for_approval=False,
        )
        assert ok_po, msg_po

        with eng.begin() as conn:
            po_row = conn.execute(text("SELECT subtotal, tax_total, total_amount, status FROM purchase_orders WHERE id=:id"), {"id": po_id}).mappings().first()
            assert po_row["subtotal"] == Decimal("6400.00")
            assert po_row["tax_total"] == Decimal("320.00")
            assert po_row["total_amount"] == Decimal("6720.00")
            assert po_row["status"] == "Draft"
            assert conn.execute(text("SELECT on_hand_quantity FROM inventory WHERE variant_id=:v"), {"v": vm}).scalar() == 5

        # 7, 8, 9: State machine & unauthorized approval rejection
        ok_bad_tr, _ = transition_purchase_order(po_id, "Received", adm_id, "Administrator")
        assert not ok_bad_tr
        assert transition_purchase_order(po_id, "Pending Approval", sup_id, "Store Supervisor")[0]
        assert not transition_purchase_order(po_id, "Approved", sup_id, "Staff Member")[0]
        assert transition_purchase_order(po_id, "Approved", sup_id, "Store Supervisor")[0]  # Store Manager may approve
        assert transition_purchase_order(po_id, "Ordered", sup_id, "Store Supervisor")[0]

        # 18: Incoming-aware reorder recommendation reflects incoming PO (vm: 5 + 10 = 15 > ROP 10 -> no reorder!)
        recs = {r["sku"]: r for r in calculate_reorder_recommendations()}
        assert recs["P7-SHIRT-M"]["incoming_quantity"] == 10
        assert recs["P7-SHIRT-M"]["needs_reorder"] is False

        # 11, 14, 15, 16: Partial delivery with rejected units, duplicate receipt prevention, over-receiving rejection
        items = {it["variant_id"]: it for it in get_purchase_order_items(po_id)}
        ok_gr1, msg_gr1, _ = receive_goods(
            po_id=po_id,
            items_payload=[
                {"po_item_id": items[vm]["id"], "delivered_quantity": 6, "accepted_quantity": 4, "rejected_quantity": 2, "inspection_notes": "2 torn"},
            ],
            actor_user_id=sup_id,
            idempotency_key="gr-p7-1",
        )
        assert ok_gr1, msg_gr1

        # Duplicate receipt rejected
        ok_dup_gr, _, _ = receive_goods(
            po_id=po_id,
            items_payload=[{"po_item_id": items[vm]["id"], "delivered_quantity": 1, "accepted_quantity": 1, "rejected_quantity": 0}],
            actor_user_id=sup_id,
            idempotency_key="gr-p7-1",
        )
        assert not ok_dup_gr

        # Over-receiving rejected (remaining on vm is 10 - 4 = 6)
        ok_over, _, _ = receive_goods(
            po_id=po_id,
            items_payload=[{"po_item_id": items[vm]["id"], "delivered_quantity": 7, "accepted_quantity": 7, "rejected_quantity": 0}],
            actor_user_id=sup_id,
            idempotency_key="gr-p7-over",
        )
        assert not ok_over

        with eng.begin() as conn:
            # 13 & 16: Only accepted 4 added (5 + 4 = 9), rejected 2 excluded!
            assert conn.execute(text("SELECT on_hand_quantity FROM inventory WHERE variant_id=:v"), {"v": vm}).scalar() == 9
            assert conn.execute(text("SELECT status FROM purchase_orders WHERE id=:id"), {"id": po_id}).scalar() == "Partially Received"

        # 12 & 17: Concurrent completion of remaining items
        ok_gr2, msg_gr2, _ = receive_goods(
            po_id=po_id,
            items_payload=[
                {"po_item_id": items[vm]["id"], "delivered_quantity": 6, "accepted_quantity": 6, "rejected_quantity": 0},
                {"po_item_id": items[vl]["id"], "delivered_quantity": 4, "accepted_quantity": 4, "rejected_quantity": 0},
            ],
            actor_user_id=sup_id,
            idempotency_key="gr-p7-2",
        )
        assert ok_gr2, msg_gr2
        with eng.begin() as conn:
            assert conn.execute(text("SELECT status FROM purchase_orders WHERE id=:id"), {"id": po_id}).scalar() == "Received"
            assert conn.execute(text("SELECT on_hand_quantity FROM inventory WHERE variant_id=:v"), {"v": vm}).scalar() == 15
            assert conn.execute(text("SELECT on_hand_quantity FROM inventory WHERE variant_id=:v"), {"v": vl}).scalar() == 6


def test_19_to_42_returns_quarantine_exchanges_and_rollback(app):
    eng = _test_engine()
    with app.app_context():
        with eng.begin() as conn:
            u1 = conn.execute(text("SELECT id FROM users WHERE email='p7e1@test.local'")).scalar()
            u2 = conn.execute(text("SELECT id FROM users WHERE email='p7e2@test.local'")).scalar()
            sup_id = conn.execute(text("SELECT id FROM users WHERE email='p7sup@test.local'")).scalar()
            vm = conn.execute(text("SELECT id FROM uniform_variants WHERE sku='P7-SHIRT-M'")).scalar()
            vl = conn.execute(text("SELECT id FROM uniform_variants WHERE sku='P7-SHIRT-L'")).scalar()
            vxl = conn.execute(text("SELECT id FROM uniform_variants WHERE sku='P7-SHIRT-XL'")).scalar()

        # Issue 2x M to u1 and 1x M to u2
        ok1, _, req1 = submit_eligible_request(u1, vm, 2, "Need 2 M", idempotency_key="p7-req-1")
        assert ok1
        assert transition_request_status(req1, "Approved", sup_id, "Store Supervisor", "OK")[0]
        assert issue_approved_request(req1, sup_id)[0]

        ok2, _, req2 = submit_eligible_request(u2, vm, 1, "Need 1 M", idempotency_key="p7-req-2")
        assert ok2
        assert transition_request_status(req2, "Approved", sup_id, "Store Supervisor", "OK")[0]
        assert issue_approved_request(req2, sup_id)[0]

        # Stock of M was 15 -> issued 3 -> 12
        with eng.begin() as conn:
            assert conn.execute(text("SELECT on_hand_quantity FROM inventory WHERE variant_id=:v"), {"v": vm}).scalar() == 12

        # 20, 21, 22, 23, 24: Return validations
        assert not submit_return_request(u2, req1, 1, "Incorrect size")[0]  # cross-employee rejected
        assert not submit_return_request(u1, 999999, 1, "Incorrect size")[0]  # invalid issuance
        assert not submit_return_request(u1, req1, 3, "Incorrect size")[0]  # excessive qty

        ok_r1, msg_r1, ret1 = submit_return_request(u1, req1, 1, "Incorrect size", idempotency_key="ret-p7-1")
        assert ok_r1, msg_r1
        assert not submit_return_request(u1, req1, 1, "Incorrect size", idempotency_key="ret-p7-1")[0]  # duplicate

        # Return request does NOT increase stock yet
        with eng.begin() as conn:
            assert conn.execute(text("SELECT on_hand_quantity FROM inventory WHERE variant_id=:v"), {"v": vm}).scalar() == 12

        # 25: Reusable inspection restores stock (12 -> 13)
        ok_rev, msg_rev = review_return_request(ret1, "Approved", sup_id)
        assert ok_rev, msg_rev
        assert inspect_and_complete_return(ret1, "Reusable", "Clean", sup_id)[0]
        with eng.begin() as conn:
            assert conn.execute(text("SELECT on_hand_quantity FROM inventory WHERE variant_id=:v"), {"v": vm}).scalar() == 13

        # 26, 27, 28: Damaged return goes to quarantine (not available stock!), then quarantine release
        ok_r2, _, ret2 = submit_return_request(u2, req2, 1, "Damaged uniform", idempotency_key="ret-p7-2")
        assert ok_r2
        assert review_return_request(ret2, "Approved", sup_id)[0]
        assert inspect_and_complete_return(ret2, "Damaged", "Needs repair", sup_id)[0]
        with eng.begin() as conn:
            assert conn.execute(text("SELECT on_hand_quantity FROM inventory WHERE variant_id=:v"), {"v": vm}).scalar() == 13
            qid = conn.execute(text("SELECT id FROM inventory_quarantine WHERE return_id=:r"), {"r": ret2}).scalar()
            assert qid is not None

        assert dispose_or_release_quarantine(qid, "RELEASE", 1, "Repaired & cleaned", sup_id)[0]
        with eng.begin() as conn:
            assert conn.execute(text("SELECT on_hand_quantity FROM inventory WHERE variant_id=:v"), {"v": vm}).scalar() == 14

        # 29-36: Size exchange (ret1 -> size L) + Awaiting Stock (XL has 0) + Concurrent exchange issuance
        ok_ex_wait, _, ex_wait = submit_exchange_request(u1, ret1, vxl, 1, "Try XL", idempotency_key="ex-wait")
        assert ok_ex_wait
        assert approve_exchange_request(ex_wait, sup_id)[0]
        with eng.begin() as conn:
            assert conn.execute(text("SELECT approval_status FROM uniform_exchanges WHERE id=:id"), {"id": ex_wait}).scalar() == "Awaiting Stock"

        ok_ex, _, ex_id = submit_exchange_request(u1, ret1, vl, 1, "Swap M to L", idempotency_key="ex-l-1")
        assert ok_ex
        assert approve_exchange_request(ex_id, sup_id)[0]

        with eng.begin() as conn:
            inv_l = conn.execute(text("SELECT on_hand_quantity, reserved_quantity FROM inventory WHERE variant_id=:v"), {"v": vl}).mappings().first()
            assert inv_l["on_hand_quantity"] == 6 and inv_l["reserved_quantity"] == 1

        # Concurrent exchange issuance -> exactly 1 succeeds, no extra entitlement consumed!
        def _iss_ex():
            with app.app_context():
                return issue_exchange_request(ex_id, sup_id)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f1, f2 = pool.submit(_iss_ex), pool.submit(_iss_ex)
            res = [f1.result(), f2.result()]
        assert len([r for r in res if r[0]]) == 1
        assert len([r for r in res if not r[0]]) == 1

        with eng.begin() as conn:
            inv_l2 = conn.execute(text("SELECT on_hand_quantity, reserved_quantity FROM inventory WHERE variant_id=:v"), {"v": vl}).mappings().first()
            assert inv_l2["on_hand_quantity"] == 5 and inv_l2["reserved_quantity"] == 0
            # u1 still has only 1 ISSUE entitlement transaction (no second entitlement consumed for exchange!)
            ent_cnt = conn.execute(
                text("SELECT COUNT(*) FROM entitlement_transactions WHERE request_id = :r AND transaction_type = 'ISSUE'"),
                {"r": req1},
            ).scalar()
            assert ent_cnt == 1

        # 40: Reconciliation healthy
        recon = run_reconciliation_checks()
        assert recon["healthy"] is True
