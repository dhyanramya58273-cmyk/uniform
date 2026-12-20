import re
from sqlalchemy import text
from models import db, fetch_records


ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}


def get_categories(active_only=True):
    sql = "SELECT id, name, description, active FROM categories"
    if active_only:
        sql += " WHERE active = TRUE"
    sql += " ORDER BY id"
    rows = fetch_records(sql)
    return [
        {"id": r[0], "name": r[1], "description": r[2] or "", "active": bool(r[3])}
        for r in rows
    ]


def get_category_by_id(category_id):
    try:
        cid = int(category_id)
    except (TypeError, ValueError):
        return None
    rows = fetch_records(
        "SELECT id, name, description, active FROM categories WHERE id = :id",
        {"id": cid},
    )
    if not rows:
        return None
    r = rows[0]
    return {"id": r[0], "name": r[1], "description": r[2] or "", "active": bool(r[3])}


def get_size_options_by_category(category_id, active_only=True):
    try:
        cid = int(category_id)
    except (TypeError, ValueError):
        return []
    sql = (
        "SELECT id, category_id, size_label, sizing_system, sort_order, active, is_custom "
        "FROM size_options WHERE category_id = :cid"
    )
    if active_only:
        sql += " AND active = TRUE"
    sql += " ORDER BY sort_order ASC, size_label ASC"
    rows = fetch_records(sql, {"cid": cid})
    return [
        {
            "id": r[0],
            "category_id": r[1],
            "size_label": r[2],
            "sizing_system": r[3],
            "sort_order": r[4],
            "active": bool(r[5]),
            "is_custom": bool(r[6]),
        }
        for r in rows
    ]


def get_all_size_labels(active_only=True):
    sql = "SELECT DISTINCT size_label, MIN(sort_order) AS ord FROM size_options"
    if active_only:
        sql += " WHERE active = TRUE"
    sql += " GROUP BY size_label ORDER BY ord ASC, size_label ASC"
    return [r[0] for r in fetch_records(sql)]


def add_custom_size_option(category_id, size_label, sizing_system="Custom", sort_order=100):
    category = get_category_by_id(category_id)
    if not category:
        return False, "Category not found.", None
    label = (size_label or "").strip()
    if not label:
        return False, "Size label is required.", None
    if len(label) > 50:
        return False, "Size label must be 50 characters or fewer.", None
    system = (sizing_system or "Custom").strip()[:50] or "Custom"
    try:
        order = int(sort_order)
    except (TypeError, ValueError):
        order = 100

    existing = fetch_records(
        "SELECT id FROM size_options WHERE category_id = :cid AND LOWER(size_label) = LOWER(:label)",
        {"cid": category["id"], "label": label},
    )
    if existing:
        return False, f"Size '{label}' already exists for {category['name']}.", None

    try:
        result = db.session.execute(
            text(
                "INSERT INTO size_options (category_id, size_label, sizing_system, sort_order, active, is_custom) "
                "VALUES (:cid, :label, :system, :sort_order, TRUE, TRUE) RETURNING id"
            ),
            {"cid": category["id"], "label": label, "system": system, "sort_order": order},
        )
        new_id = result.scalar()
        db.session.commit()
        return True, f"Custom size '{label}' added to {category['name']}.", new_id
    except Exception:
        db.session.rollback()
        raise


def toggle_size_option(size_option_id):
    try:
        sid = int(size_option_id)
    except (TypeError, ValueError):
        return False, "Invalid size option ID."
    try:
        result = db.session.execute(
            text("UPDATE size_options SET active = NOT active WHERE id = :id"),
            {"id": sid},
        )
        if result.rowcount != 1:
            db.session.rollback()
            return False, "Size option not found."
        db.session.commit()
        return True, "Size option status updated."
    except Exception:
        db.session.rollback()
        raise


def get_category_size_charts():
    rows = fetch_records(
        "SELECT c.id, c.name, so.size_label, so.sizing_system, so.sort_order "
        "FROM categories c "
        "JOIN size_options so ON so.category_id = c.id "
        "WHERE c.active = TRUE AND so.active = TRUE "
        "ORDER BY c.id ASC, so.sort_order ASC, so.size_label ASC"
    )
    charts = {}
    for cid, cname, slabel, ssys, _ in rows:
        entry = charts.setdefault(cid, {"category_name": cname, "sizing_system": ssys, "sizes": []})
        entry["sizes"].append(slabel)
    return charts


def _normalize_code(value):
    return re.sub(r"[^A-Za-z0-9_-]+", "-", (value or "").strip().upper()).strip("-")


def create_product_with_variants(
    product_code,
    product_name,
    category_id,
    description="",
    image_url="",
    active=True,
    variants_data=None,
    performed_by=None,
):
    """Create a uniform product and one or more size/colour variants with initial inventory atomically."""
    code = _normalize_code(product_code)
    name = (product_name or "").strip()
    if not code:
        return False, "Product code is required.", None
    if not name:
        return False, "Product name is required.", None
    category = get_category_by_id(category_id)
    if not category:
        return False, "Please select a valid category.", None
    if not variants_data:
        return False, "Select at least one size variant.", None

    if fetch_records("SELECT id FROM uniform_products WHERE LOWER(product_code) = LOWER(:c)", {"c": code}):
        return False, f"Product code '{code}' already exists.", None

    try:
        prod_id = db.session.execute(
            text(
                "INSERT INTO uniform_products (product_code, product_name, category_id, description, image_url, active) "
                "VALUES (:code, :name, :cid, :desc, :img, :active) RETURNING id"
            ),
            {
                "code": code,
                "name": name,
                "cid": category["id"],
                "desc": (description or "").strip(),
                "img": (image_url or "").strip() or None,
                "active": bool(active),
            },
        ).scalar()

        seen_skus = set()
        seen_combos = set()
        for v in variants_data:
            try:
                size_id = int(v["size_option_id"])
            except (KeyError, TypeError, ValueError):
                db.session.rollback()
                return False, "Invalid size option selected.", None

            size_check = fetch_records(
                "SELECT id, size_label FROM size_options WHERE id = :sid AND category_id = :cid AND active = TRUE",
                {"sid": size_id, "cid": category["id"]},
            )
            if not size_check:
                db.session.rollback()
                return False, "Selected size does not belong to the chosen category.", None

            colour = (v.get("colour") or "Standard").strip() or "Standard"
            sku = _normalize_code(v.get("sku") or f"{code}-{size_check[0][1]}-{colour[:3]}")
            if not sku:
                db.session.rollback()
                return False, "SKU is required for each variant.", None
            if sku.lower() in seen_skus:
                db.session.rollback()
                return False, f"Duplicate SKU '{sku}' in submission.", None
            seen_skus.add(sku.lower())

            combo = (size_id, colour.lower())
            if combo in seen_combos:
                db.session.rollback()
                return False, f"Duplicate size and colour combination ({size_check[0][1]} / {colour}).", None
            seen_combos.add(combo)

            if fetch_records("SELECT id FROM uniform_variants WHERE LOWER(sku) = LOWER(:sku)", {"sku": sku}):
                db.session.rollback()
                return False, f"SKU '{sku}' already exists.", None

            try:
                init_qty = int(v.get("initial_stock", 0))
                reorder_lvl = int(v.get("reorder_level", 5))
            except (TypeError, ValueError):
                db.session.rollback()
                return False, "Stock and reorder level must be whole numbers.", None

            if init_qty < 0:
                db.session.rollback()
                return False, "Initial stock cannot be negative.", None
            if reorder_lvl < 0:
                db.session.rollback()
                return False, "Reorder level cannot be negative.", None

            var_id = db.session.execute(
                text(
                    "INSERT INTO uniform_variants (product_id, size_option_id, sku, colour, measurement_info, active) "
                    "VALUES (:pid, :sid, :sku, :colour, :meas, :active) RETURNING id"
                ),
                {
                    "pid": prod_id,
                    "sid": size_id,
                    "sku": sku,
                    "colour": colour,
                    "meas": (v.get("measurement_info") or "").strip() or None,
                    "active": bool(v.get("active", active)),
                },
            ).scalar()

            db.session.execute(
                text(
                    "INSERT INTO inventory (variant_id, on_hand_quantity, reserved_quantity, reorder_level) "
                    "VALUES (:vid, :qty, 0, :reorder)"
                ),
                {"vid": var_id, "qty": init_qty, "reorder": reorder_lvl},
            )

            db.session.execute(
                text(
                    "INSERT INTO inventory_transactions "
                    "(variant_id, delta, quantity_before, quantity_after, transaction_type, reason, performed_by) "
                    "VALUES (:vid, :delta, 0, :qty_after, 'INITIAL', 'Initial variant stock', :uid)"
                ),
                {"vid": var_id, "delta": init_qty, "qty_after": init_qty, "uid": performed_by},
            )

        db.session.commit()
        return True, "Uniform product and variants created successfully.", prod_id
    except Exception:
        db.session.rollback()
        raise


def add_variant_to_product(
    product_id,
    size_option_id,
    sku,
    colour="Standard",
    measurement_info="",
    initial_stock=0,
    reorder_level=5,
    active=True,
    performed_by=None,
):
    try:
        pid = int(product_id)
        sid = int(size_option_id)
        init_qty = int(initial_stock)
        reorder_lvl = int(reorder_level)
    except (TypeError, ValueError):
        return False, "Invalid numeric value.", None

    if init_qty < 0 or reorder_lvl < 0:
        return False, "Stock and reorder level cannot be negative.", None

    prod = fetch_records("SELECT id, product_code, category_id FROM uniform_products WHERE id = :id", {"id": pid})
    if not prod:
        return False, "Product not found.", None

    size_row = fetch_records(
        "SELECT id, size_label FROM size_options WHERE id = :sid AND category_id = :cid AND active = TRUE",
        {"sid": sid, "cid": prod[0][2]},
    )
    if not size_row:
        return False, "Selected size is invalid for this product category.", None

    colour_clean = (colour or "Standard").strip() or "Standard"
    sku_clean = _normalize_code(sku or f"{prod[0][1]}-{size_row[0][1]}-{colour_clean[:3]}")
    if not sku_clean:
        return False, "SKU is required.", None

    if fetch_records("SELECT id FROM uniform_variants WHERE LOWER(sku) = LOWER(:sku)", {"sku": sku_clean}):
        return False, f"SKU '{sku_clean}' already exists.", None

    if fetch_records(
        "SELECT id FROM uniform_variants WHERE product_id = :pid AND size_option_id = :sid AND LOWER(colour) = LOWER(:col)",
        {"pid": pid, "sid": sid, "col": colour_clean},
    ):
        return False, f"Variant {size_row[0][1]} / {colour_clean} already exists for this product.", None

    try:
        var_id = db.session.execute(
            text(
                "INSERT INTO uniform_variants (product_id, size_option_id, sku, colour, measurement_info, active) "
                "VALUES (:pid, :sid, :sku, :colour, :meas, :active) RETURNING id"
            ),
            {
                "pid": pid,
                "sid": sid,
                "sku": sku_clean,
                "colour": colour_clean,
                "meas": (measurement_info or "").strip() or None,
                "active": bool(active),
            },
        ).scalar()

        db.session.execute(
            text(
                "INSERT INTO inventory (variant_id, on_hand_quantity, reserved_quantity, reorder_level) "
                "VALUES (:vid, :qty, 0, :reorder)"
            ),
            {"vid": var_id, "qty": init_qty, "reorder": reorder_lvl},
        )
        db.session.execute(
            text(
                "INSERT INTO inventory_transactions "
                "(variant_id, delta, quantity_before, quantity_after, transaction_type, reason, performed_by) "
                "VALUES (:vid, :delta, 0, :qty_after, 'INITIAL', 'Added new variant', :uid)"
            ),
            {"vid": var_id, "delta": init_qty, "qty_after": init_qty, "uid": performed_by},
        )
        db.session.commit()
        return True, "Variant added successfully.", var_id
    except Exception:
        db.session.rollback()
        raise


def adjust_variant_stock(variant_id, delta, transaction_type, reason, performed_by=None):
    """Inventory operation layer: delegates to PostgreSQL sp_adjust_inventory."""
    try:
        vid = int(variant_id)
        delta_int = int(delta)
    except (TypeError, ValueError):
        return False, "Quantity adjustment must be a whole integer."

    try:
        db.session.execute(
            text("CALL public.sp_adjust_inventory(:vid, :delta, :tx_type, :reason, :uid)"),
            {
                "vid": vid,
                "delta": delta_int,
                "tx_type": transaction_type,
                "reason": (reason or "").strip(),
                "uid": int(performed_by) if performed_by is not None else None,
            },
        )
        db.session.commit()
        return True, "Stock updated successfully."
    except Exception as exc:
        db.session.rollback()
        msg = str(getattr(exc, "orig", exc)).splitlines()[0]
        return False, msg


def get_variant_detail(variant_id):
    try:
        vid = int(variant_id)
    except (TypeError, ValueError):
        return None
    rows = fetch_records(
        """
        SELECT
            v.id, v.product_id, v.size_option_id, v.sku, v.colour, v.measurement_info, v.active,
            p.product_code, p.product_name, p.category_id, p.description, p.image_url, p.active AS product_active,
            c.name AS category_name, so.size_label, so.sizing_system,
            inv.on_hand_quantity, inv.reserved_quantity, inv.reorder_level
        FROM uniform_variants v
        JOIN uniform_products p ON p.id = v.product_id
        JOIN categories c ON c.id = p.category_id
        JOIN size_options so ON so.id = v.size_option_id
        JOIN inventory inv ON inv.variant_id = v.id
        WHERE v.id = :vid
        """,
        {"vid": vid},
    )
    if not rows:
        return None
    r = rows[0]
    on_hand = int(r[16])
    reserved = int(r[17])
    return {
        "variant_id": r[0],
        "product_id": r[1],
        "size_option_id": r[2],
        "sku": r[3],
        "colour": r[4],
        "measurement_info": r[5] or "",
        "variant_active": bool(r[6]),
        "product_code": r[7],
        "product_name": r[8],
        "category_id": r[9],
        "description": r[10] or "",
        "image_url": r[11] or "",
        "product_active": bool(r[12]),
        "category_name": r[13],
        "size_label": r[14],
        "sizing_system": r[15],
        "on_hand_quantity": on_hand,
        "reserved_quantity": reserved,
        "available_quantity": max(on_hand - reserved, 0),
        "reorder_level": int(r[18]),
    }


def update_product_and_variant_metadata(
    variant_id,
    product_name,
    category_id,
    description,
    image_url,
    product_active,
    sku,
    colour,
    measurement_info,
    variant_active,
    reorder_level,
):
    detail = get_variant_detail(variant_id)
    if not detail:
        return False, "Variant not found."

    name = (product_name or "").strip()
    sku_clean = _normalize_code(sku)
    colour_clean = (colour or "Standard").strip() or "Standard"
    if not name or not sku_clean:
        return False, "Product name and SKU are required."
    if not get_category_by_id(category_id):
        return False, "Invalid category selected."

    try:
        reorder_lvl = int(reorder_level)
    except (TypeError, ValueError):
        return False, "Reorder level must be a whole number."
    if reorder_lvl < 0:
        return False, "Reorder level cannot be negative."

    dup_sku = fetch_records(
        "SELECT id FROM uniform_variants WHERE LOWER(sku) = LOWER(:sku) AND id != :vid",
        {"sku": sku_clean, "vid": detail["variant_id"]},
    )
    if dup_sku:
        return False, f"SKU '{sku_clean}' is already used by another variant."

    try:
        db.session.execute(
            text(
                "UPDATE uniform_products "
                "SET product_name = :name, category_id = :cid, description = :desc, "
                "image_url = COALESCE(:img, image_url), active = :active, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = :pid"
            ),
            {
                "name": name,
                "cid": int(category_id),
                "desc": (description or "").strip(),
                "img": (image_url or "").strip() or None,
                "active": bool(product_active),
                "pid": detail["product_id"],
            },
        )
        db.session.execute(
            text(
                "UPDATE uniform_variants "
                "SET sku = :sku, colour = :colour, measurement_info = :meas, active = :active "
                "WHERE id = :vid"
            ),
            {
                "sku": sku_clean,
                "colour": colour_clean,
                "meas": (measurement_info or "").strip() or None,
                "active": bool(variant_active),
                "vid": detail["variant_id"],
            },
        )
        db.session.execute(
            text("UPDATE inventory SET reorder_level = :reorder, updated_at = CURRENT_TIMESTAMP WHERE variant_id = :vid"),
            {"reorder": reorder_lvl, "vid": detail["variant_id"]},
        )
        db.session.commit()
        return True, "Product and variant metadata updated successfully."
    except Exception:
        db.session.rollback()
        raise


def get_supervisor_inventory_list(
    search="",
    category_id="",
    size_label="",
    colour="",
    availability="",
):
    sql = """
        SELECT
            v.id AS variant_id, p.id AS product_id, p.product_code, p.product_name,
            c.name AS category_name, so.size_label, v.sku, v.colour, v.measurement_info,
            inv.on_hand_quantity, inv.reserved_quantity, inv.reorder_level,
            (inv.on_hand_quantity - inv.reserved_quantity) AS available_quantity,
            p.active AS product_active, v.active AS variant_active
        FROM uniform_variants v
        JOIN uniform_products p ON p.id = v.product_id
        JOIN categories c ON c.id = p.category_id
        JOIN size_options so ON so.id = v.size_option_id
        JOIN inventory inv ON inv.variant_id = v.id
        WHERE 1=1
    """
    params = {}
    if search and search.strip():
        params["q"] = f"%{search.strip()}%"
        sql += " AND (LOWER(p.product_name) LIKE LOWER(:q) OR LOWER(p.product_code) LIKE LOWER(:q) OR LOWER(v.sku) LIKE LOWER(:q))"
    if category_id:
        try:
            params["cid"] = int(category_id)
            sql += " AND p.category_id = :cid"
        except (TypeError, ValueError):
            pass
    if size_label:
        params["slabel"] = size_label.strip()
        sql += " AND so.size_label = :slabel"
    if colour and colour.strip():
        params["col"] = f"%{colour.strip()}%"
        sql += " AND LOWER(v.colour) LIKE LOWER(:col)"
    if availability == "in_stock":
        sql += " AND p.active = TRUE AND v.active = TRUE AND (inv.on_hand_quantity - inv.reserved_quantity) > 0"
    elif availability == "low_stock":
        sql += " AND p.active = TRUE AND v.active = TRUE AND (inv.on_hand_quantity - inv.reserved_quantity) > 0 AND (inv.on_hand_quantity - inv.reserved_quantity) <= inv.reorder_level"
    elif availability == "out_of_stock":
        sql += " AND (inv.on_hand_quantity - inv.reserved_quantity) <= 0"
    elif availability == "inactive":
        sql += " AND (p.active = FALSE OR v.active = FALSE)"

    sql += " ORDER BY p.product_name ASC, so.sort_order ASC, v.colour ASC, v.id ASC"
    rows = fetch_records(sql, params)
    result = []
    for r in rows:
        is_active = bool(r[13]) and bool(r[14])
        avail = int(r[12])
        status_label = "Active" if is_active else "Inactive"
        result.append({
            "variant_id": r[0],
            "product_id": r[1],
            "product_code": r[2],
            "product_name": r[3],
            "category_name": r[4],
            "size_label": r[5],
            "sku": r[6],
            "colour": r[7],
            "measurement_info": r[8] or "",
            "on_hand_quantity": int(r[9]),
            "reserved_quantity": int(r[10]),
            "reorder_level": int(r[11]),
            "available_quantity": avail,
            "is_low_stock": is_active and 0 < avail <= int(r[11]),
            "status_label": status_label,
            "status_class": status_label.lower(),
        })
    return result


def get_staff_catalog_products(search="", category_id="", size_label=""):
    sql = """
        SELECT
            p.id AS product_id, p.product_code, p.product_name, p.description, p.image_url,
            c.id AS category_id, c.name AS category_name,
            v.id AS variant_id, v.sku, v.colour, v.measurement_info, v.active AS variant_active,
            so.size_label, so.sizing_system, so.sort_order,
            inv.on_hand_quantity, inv.reserved_quantity
        FROM uniform_products p
        JOIN categories c ON c.id = p.category_id
        JOIN uniform_variants v ON v.product_id = p.id
        JOIN size_options so ON so.id = v.size_option_id
        JOIN inventory inv ON inv.variant_id = v.id
        WHERE p.active = TRUE AND c.active = TRUE
    """
    params = {}
    if search and search.strip():
        params["q"] = f"%{search.strip()}%"
        sql += " AND (LOWER(p.product_name) LIKE LOWER(:q) OR LOWER(v.sku) LIKE LOWER(:q) OR LOWER(c.name) LIKE LOWER(:q))"
    if category_id:
        try:
            params["cid"] = int(category_id)
            sql += " AND p.category_id = :cid"
        except (TypeError, ValueError):
            pass
    if size_label:
        params["slabel"] = size_label.strip()
        sql += " AND so.size_label = :slabel"

    sql += " ORDER BY p.product_name ASC, so.sort_order ASC, v.colour ASC"
    rows = fetch_records(sql, params)

    products_map = {}
    for r in rows:
        pid = r[0]
        if pid not in products_map:
            products_map[pid] = {
                "product_id": pid,
                "product_code": r[1],
                "product_name": r[2],
                "description": r[3] or "Standard industrial protective uniform.",
                "image_url": r[4] or "",
                "category_id": r[5],
                "category_name": r[6],
                "sizing_system": r[13],
                "variants": [],
                "total_available": 0,
            }
        avail = max(int(r[15]) - int(r[16]), 0)
        is_avail = bool(r[11]) and avail > 0
        products_map[pid]["variants"].append({
            "variant_id": r[7],
            "sku": r[8],
            "colour": r[9],
            "measurement_info": r[10] or "",
            "variant_active": bool(r[11]),
            "size_label": r[12],
            "sizing_system": r[13],
            "available_quantity": avail,
            "is_requestable": is_avail,
        })
        if is_avail:
            products_map[pid]["total_available"] += avail

    return list(products_map.values())


def get_browse_reference_data():
    """One round trip for get_categories(True), get_all_size_labels(True) and get_category_size_charts();
    same filters, ordering and output shapes as those functions."""
    cats, labels, chart_rows = fetch_records(
        """
        SELECT
            (SELECT COALESCE(json_agg(json_build_array(id, name, description, active) ORDER BY id), '[]')
               FROM categories WHERE active = TRUE),
            (SELECT COALESCE(json_agg(x.size_label ORDER BY x.ord ASC, x.size_label ASC), '[]')
               FROM (SELECT size_label, MIN(sort_order) AS ord FROM size_options
                      WHERE active = TRUE GROUP BY size_label) x),
            (SELECT COALESCE(json_agg(json_build_array(c.id, c.name, so.size_label, so.sizing_system)
                                      ORDER BY c.id ASC, so.sort_order ASC, so.size_label ASC), '[]')
               FROM categories c JOIN size_options so ON so.category_id = c.id
              WHERE c.active = TRUE AND so.active = TRUE)
        """
    )[0]
    categories = [{"id": r[0], "name": r[1], "description": r[2] or "", "active": bool(r[3])} for r in cats]
    charts = {}
    for cid, cname, slabel, ssys in chart_rows:
        entry = charts.setdefault(cid, {"category_name": cname, "sizing_system": ssys, "sizes": []})
        entry["sizes"].append(slabel)
    return categories, list(labels), charts
