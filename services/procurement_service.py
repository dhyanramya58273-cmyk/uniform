from decimal import Decimal, ROUND_HALF_UP
import secrets
from sqlalchemy import text
from models import db, fetch_records


PO_TRANSITIONS = {
    "Draft": {"Pending Approval", "Cancelled"},
    "Pending Approval": {"Approved", "Cancelled"},
    "Approved": {"Ordered", "Cancelled"},
    "Ordered": {"Partially Received", "Received"},
    "Partially Received": {"Partially Received", "Received"},
    "Received": set(),
    "Cancelled": set(),
}


def _money(val):
    return Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def list_suppliers(active_only=False):
    where = "WHERE s.is_active = TRUE" if active_only else ""
    rows = fetch_records(
        f"""
        SELECT s.id, s.supplier_code, s.supplier_name, s.contact_person, s.email,
               s.phone, s.address, s.tax_registration_id, s.is_active,
               (SELECT COUNT(*) FROM purchase_orders po WHERE po.supplier_id = s.id) AS po_count
        FROM suppliers s
        {where}
        ORDER BY s.supplier_name ASC
        """
    )
    return [
        {
            "id": r[0], "supplier_code": r[1], "supplier_name": r[2],
            "contact_person": r[3] or "", "email": r[4] or "", "phone": r[5] or "",
            "address": r[6] or "", "tax_registration_id": r[7] or "",
            "is_active": bool(r[8]), "po_count": int(r[9]),
        }
        for r in rows
    ]


def create_supplier(supplier_code, supplier_name, contact_person="", email="", phone="", address="", tax_registration_id=""):
    code = (supplier_code or "").strip().upper()
    name = (supplier_name or "").strip()
    if not code or not name:
        return False, "Supplier code and supplier name are required.", None
    if fetch_records("SELECT id FROM suppliers WHERE LOWER(supplier_code) = LOWER(:c)", {"c": code}):
        return False, f"Supplier code '{code}' already exists.", None
    try:
        sid = db.session.execute(
            text(
                """
                INSERT INTO suppliers (supplier_code, supplier_name, contact_person, email, phone, address, tax_registration_id)
                VALUES (:c, :n, :cp, :em, :ph, :addr, :tax)
                RETURNING id
                """
            ),
            {
                "c": code, "n": name,
                "cp": (contact_person or "").strip() or None,
                "em": (email or "").strip() or None,
                "ph": (phone or "").strip() or None,
                "addr": (address or "").strip() or None,
                "tax": (tax_registration_id or "").strip() or None,
            },
        ).scalar()
        db.session.commit()
        return True, f"Supplier '{name}' created.", sid
    except Exception as exc:
        db.session.rollback()
        return False, str(getattr(exc, "orig", exc)).splitlines()[0], None


def list_supplier_products():
    rows = fetch_records(
        """
        SELECT sp.id, s.supplier_name, s.supplier_code, v.id AS variant_id, v.sku,
               p.product_name, so.size_label, sp.supplier_sku, sp.unit_price, sp.currency,
               sp.lead_time_days, sp.minimum_order_quantity, sp.is_active, sp.supplier_id
        FROM supplier_products sp
        JOIN suppliers s ON s.id = sp.supplier_id
        JOIN uniform_variants v ON v.id = sp.uniform_variant_id
        JOIN uniform_products p ON p.id = v.product_id
        JOIN size_options so ON so.id = v.size_option_id
        ORDER BY s.supplier_name ASC, p.product_name ASC
        """
    )
    return [
        {
            "id": r[0], "supplier_name": r[1], "supplier_code": r[2],
            "variant_id": r[3], "sku": r[4], "product_name": r[5], "size_label": r[6],
            "supplier_sku": r[7] or "", "unit_price": r[8], "currency": r[9],
            "lead_time_days": int(r[10]), "minimum_order_quantity": int(r[11]),
            "is_active": bool(r[12]), "supplier_id": r[13],
        }
        for r in rows
    ]


def map_supplier_product(supplier_id, variant_id, unit_price, supplier_sku="", lead_time_days=7, moq=1, currency="INR"):
    try:
        sid = int(supplier_id)
        vid = int(variant_id)
        price = _money(unit_price)
        lt = int(lead_time_days)
        min_qty = int(moq)
    except Exception:
        return False, "Invalid supplier, variant, price, or quantity.", None

    if price < Decimal("0") or lt < 0 or min_qty <= 0:
        return False, "Unit price and lead time must be non-negative, and MOQ must be positive.", None

    if fetch_records(
        "SELECT id FROM supplier_products WHERE supplier_id = :s AND uniform_variant_id = :v",
        {"s": sid, "v": vid},
    ):
        return False, "This supplier is already mapped to the selected variant.", None

    try:
        sp_id = db.session.execute(
            text(
                """
                INSERT INTO supplier_products (
                    supplier_id, uniform_variant_id, supplier_sku, unit_price, currency, lead_time_days, minimum_order_quantity
                )
                VALUES (:s, :v, :ssku, :p, :cur, :lt, :moq)
                RETURNING id
                """
            ),
            {
                "s": sid, "v": vid, "ssku": (supplier_sku or "").strip() or None,
                "p": price, "cur": (currency or "INR").strip().upper(), "lt": lt, "moq": min_qty,
            },
        ).scalar()
        db.session.commit()
        return True, "Supplier product mapping saved.", sp_id
    except Exception as exc:
        db.session.rollback()
        return False, str(getattr(exc, "orig", exc)).splitlines()[0], None


def create_purchase_order(supplier_id, items_payload, created_by, expected_delivery_date=None, notes="", submit_for_approval=False):
    """Create a multi-line purchase order with backend-calculated monetary totals (NUMERIC)."""
    try:
        sid = int(supplier_id)
    except (TypeError, ValueError):
        return False, "Please select a valid supplier.", None

    if not items_payload:
        return False, "Purchase order must contain at least one item.", None

    sup = fetch_records("SELECT id, is_active FROM suppliers WHERE id = :s", {"s": sid})
    if not sup or not bool(sup[0][1]):
        return False, "Selected supplier is invalid or inactive.", None

    computed_lines = []
    subtotal = Decimal("0.00")
    tax_total = Decimal("0.00")
    seen_variants = set()

    for line in items_payload:
        try:
            vid = int(line["variant_id"])
            qty = int(line["ordered_quantity"])
            unit_price = _money(line["unit_price"])
            tax_rate = Decimal(str(line.get("tax_rate", "0")))
            discount = _money(line.get("discount_amount", "0"))
        except Exception:
            return False, "Invalid purchase order line values.", None

        if qty <= 0 or unit_price < Decimal("0") or tax_rate < Decimal("0") or discount < Decimal("0"):
            return False, "Quantities must be positive and prices/taxes/discounts non-negative.", None
        if vid in seen_variants:
            return False, "Duplicate variant in the same purchase order.", None
        seen_variants.add(vid)

        base_amt = (unit_price * qty) - discount
        if base_amt < Decimal("0"):
            return False, "Discount cannot exceed line subtotal.", None
        line_tax = (base_amt * tax_rate / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        line_total = base_amt + line_tax
        subtotal += base_amt
        tax_total += line_tax
        computed_lines.append({
            "vid": vid, "qty": qty, "unit_price": unit_price,
            "tax_rate": tax_rate, "discount": discount, "line_total": line_total,
        })

    grand_total = subtotal + tax_total
    po_num = f"PO-{secrets.token_hex(4).upper()}"
    status = "Pending Approval" if submit_for_approval else "Draft"

    try:
        po_id = db.session.execute(
            text(
                """
                INSERT INTO purchase_orders (
                    po_number, supplier_id, expected_delivery_date, status, currency,
                    subtotal, tax_total, total_amount, notes, created_by
                )
                VALUES (:num, :sid, :edd, :st, 'INR', :sub, :tax, :tot, :notes, :cby)
                RETURNING id
                """
            ),
            {
                "num": po_num, "sid": sid,
                "edd": (expected_delivery_date or "").strip() or None,
                "st": status, "sub": subtotal, "tax": tax_total, "tot": grand_total,
                "notes": (notes or "").strip() or None,
                "cby": int(created_by) if created_by is not None else None,
            },
        ).scalar()

        for cl in computed_lines:
            db.session.execute(
                text(
                    """
                    INSERT INTO purchase_order_items (
                        purchase_order_id, uniform_variant_id, ordered_quantity,
                        unit_price, tax_rate, discount_amount, line_total
                    )
                    VALUES (:po, :vid, :qty, :up, :tr, :disc, :lt)
                    """
                ),
                {
                    "po": po_id, "vid": cl["vid"], "qty": cl["qty"],
                    "up": cl["unit_price"], "tr": cl["tax_rate"],
                    "disc": cl["discount"], "lt": cl["line_total"],
                },
            )
        db.session.commit()
        return True, f"Purchase order {po_num} created ({status}).", po_id
    except Exception as exc:
        db.session.rollback()
        return False, str(getattr(exc, "orig", exc)).splitlines()[0], None


def transition_purchase_order(po_id, target_status, actor_user_id, actor_role):
    if target_status == "Approved" and actor_role not in ("Administrator", "Store Supervisor"):
        return False, "Only an Administrator or Store Manager can approve purchase orders."

    try:
        po = db.session.execute(
            text("SELECT id, status, po_number FROM purchase_orders WHERE id = :id FOR UPDATE"),
            {"id": int(po_id)},
        ).mappings().first()
        if not po:
            db.session.rollback()
            return False, "Purchase order not found."
        if target_status not in PO_TRANSITIONS.get(po["status"], set()):
            db.session.rollback()
            return False, f"Cannot transition purchase order from {po['status']} to {target_status}."

        if target_status == "Approved":
            db.session.execute(
                text(
                    "UPDATE purchase_orders SET status = 'Approved', approved_by = :uid, approved_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"uid": int(actor_user_id), "id": int(po_id)},
            )
        elif target_status == "Ordered":
            db.session.execute(
                text(
                    "UPDATE purchase_orders SET status = 'Ordered', ordered_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"id": int(po_id)},
            )
        else:
            db.session.execute(
                text(
                    "UPDATE purchase_orders SET status = :st, updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"st": target_status, "id": int(po_id)},
            )
        db.session.commit()
        return True, f"Purchase order {po['po_number']} updated to {target_status}."
    except Exception as exc:
        db.session.rollback()
        return False, str(getattr(exc, "orig", exc)).splitlines()[0]


def receive_goods(po_id, items_payload, actor_user_id, supplier_delivery_ref="", notes="", idempotency_key=None):
    """Atomically record a goods receipt (partial or full) and update usable stock only for accepted units."""
    if not items_payload:
        return False, "At least one receipt line is required.", None
    ikey = (idempotency_key or "").strip() or None
    if ikey and fetch_records("SELECT id FROM goods_receipts WHERE idempotency_key = :k", {"k": ikey}):
        return False, "Duplicate goods receipt submission detected.", None

    rcpt_num = f"GR-{secrets.token_hex(4).upper()}"
    try:
        gr_id = db.session.execute(
            text(
                """
                INSERT INTO goods_receipts (
                    receipt_number, purchase_order_id, supplier_delivery_ref, received_by, notes, idempotency_key
                )
                VALUES (:num, :po, :dref, :rby, :notes, :ikey)
                RETURNING id
                """
            ),
            {
                "num": rcpt_num, "po": int(po_id),
                "dref": (supplier_delivery_ref or "").strip() or None,
                "rby": int(actor_user_id) if actor_user_id is not None else None,
                "notes": (notes or "").strip() or None,
                "ikey": ikey,
            },
        ).scalar()

        for line in items_payload:
            db.session.execute(
                text("CALL public.sp_receive_purchase_order_item(:gr, :poi, :deliv, :acc, :rej, :notes, :act)"),
                {
                    "gr": gr_id,
                    "poi": int(line["po_item_id"]),
                    "deliv": int(line["delivered_quantity"]),
                    "acc": int(line["accepted_quantity"]),
                    "rej": int(line["rejected_quantity"]),
                    "notes": (line.get("inspection_notes") or "").strip() or None,
                    "act": int(actor_user_id) if actor_user_id is not None else None,
                },
            )
        db.session.commit()
        return True, f"Goods receipt {rcpt_num} recorded.", gr_id
    except Exception as exc:
        db.session.rollback()
        return False, str(getattr(exc, "orig", exc)).splitlines()[0], None


def list_purchase_orders():
    rows = fetch_records(
        """
        SELECT po.id, po.po_number, s.supplier_name, po.order_date, po.expected_delivery_date,
               po.status, po.currency, po.total_amount,
               COALESCE(cb.name, 'System'), COALESCE(ab.name, '—')
        FROM purchase_orders po
        JOIN suppliers s ON s.id = po.supplier_id
        LEFT JOIN users cb ON cb.id = po.created_by
        LEFT JOIN users ab ON ab.id = po.approved_by
        ORDER BY po.id DESC
        """
    )
    return [
        {
            "id": r[0], "po_number": r[1], "supplier_name": r[2],
            "order_date": r[3].isoformat() if r[3] else "",
            "expected_delivery_date": r[4].isoformat() if r[4] else "",
            "status": r[5], "currency": r[6], "total_amount": r[7],
            "created_by": r[8], "approved_by": r[9],
        }
        for r in rows
    ]


def get_purchase_order_items(po_id):
    rows = fetch_records(
        """
        SELECT poi.id, poi.uniform_variant_id, v.sku, p.product_name, so.size_label,
               poi.ordered_quantity, poi.received_quantity, poi.unit_price, poi.line_total
        FROM purchase_order_items poi
        JOIN uniform_variants v ON v.id = poi.uniform_variant_id
        JOIN uniform_products p ON p.id = v.product_id
        JOIN size_options so ON so.id = v.size_option_id
        WHERE poi.purchase_order_id = :po
        ORDER BY poi.id ASC
        """,
        {"po": int(po_id)},
    )
    return [
        {
            "id": r[0], "variant_id": r[1], "sku": r[2], "product_name": r[3], "size_label": r[4],
            "ordered_quantity": int(r[5]), "received_quantity": int(r[6]),
            "remaining_quantity": int(r[5]) - int(r[6]),
            "unit_price": r[7], "line_total": r[8],
        }
        for r in rows
    ]
