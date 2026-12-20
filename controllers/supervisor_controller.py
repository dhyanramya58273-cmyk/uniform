import os
import time
import uuid
from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.utils import secure_filename

from controllers.auth_helpers import supervisor_required
from models import db, fetch_records
from models.admin_model import get_departments
from models.audit_model import get_active_stock_alerts
from services.qr_service import (
    confirm_qr_issuance,
    decode_qr_image_bytes,
    get_receipt_by_request,
    verify_collection_credential,
)
from services.procurement_service import (
    create_purchase_order,
    get_purchase_order_items,
    list_purchase_orders,
    list_supplier_products,
    list_suppliers,
    receive_goods,
    transition_purchase_order,
)
from services.return_exchange_service import (
    RETURN_CONDITIONS,
    approve_exchange_request,
    dispose_or_release_quarantine,
    inspect_and_complete_return,
    issue_exchange_request,
    list_exchanges,
    list_quarantined_inventory,
    list_returns,
    review_return_request,
)
from services.reorder_service import calculate_reorder_recommendations
from services.request_service import get_request_timeline
from services.reservation_service import expire_due_reservations, get_reservations_list, release_reservation
from models.catalog_model import (
    ALLOWED_IMAGE_EXTENSIONS,
    add_custom_size_option,
    add_variant_to_product,
    adjust_variant_stock,
    create_product_with_variants,
    get_all_size_labels,
    get_categories,
    get_category_size_charts,
    get_size_options_by_category,
    get_supervisor_inventory_list,
    get_variant_detail,
    toggle_size_option,
    update_product_and_variant_metadata,
)
from models.supervisor_model import (
    approve_uniform_request,
    complete_uniform_request,
    get_recent_uniform_requests,
    get_supervisor_dashboard_stats,
    get_supervisor_request_history,
    get_supervisor_requests_list,
    get_uniform_processing_list,
    issue_uniform_request,
    reject_uniform_request,
    review_uniform_request,
)

supervisor_bp = Blueprint("supervisor", __name__, url_prefix="/supervisor")

MAX_IMAGE_BYTES = 2 * 1024 * 1024  # 2 MB


def _save_uploaded_image(file_storage):
    if not file_storage or not file_storage.filename:
        return None, None
    filename = secure_filename(file_storage.filename)
    if "." not in filename:
        return None, "Invalid image filename."
    ext = filename.rsplit(".", 1)[1].lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        return None, "Unsupported image format. Use PNG, JPG, JPEG, or WEBP."

    file_storage.stream.seek(0, os.SEEK_END)
    size = file_storage.stream.tell()
    file_storage.stream.seek(0)
    if size > MAX_IMAGE_BYTES:
        return None, "Image size must not exceed 2 MB."

    upload_dir = os.path.join(current_app.static_folder, "uploads", "uniforms")
    os.makedirs(upload_dir, exist_ok=True)
    unique_name = f"{uuid.uuid4().hex}_{filename}"
    file_storage.save(os.path.join(upload_dir, unique_name))
    return f"/static/uploads/uniforms/{unique_name}", None


def _sanitize_image_url(raw_url):
    url = (raw_url or "").strip()
    if not url:
        return ""
    if url.startswith(("https://", "http://", "/static/")):
        return url
    return ""


@supervisor_bp.route("/dashboard")
@supervisor_required
def dashboard():
    stats = get_supervisor_dashboard_stats()
    recent_requests = get_recent_uniform_requests(5)
    stock_alerts = get_active_stock_alerts()
    return render_template(
        "supervisor_dashboard.html",
        stats=stats,
        recent_requests=recent_requests,
        stock_alerts=stock_alerts,
    )


@supervisor_bp.route("/uniforms")
@supervisor_required
def uniforms():
    search = request.args.get("search", "")
    category_id = request.args.get("category_id", "")
    size_filter = request.args.get("size", "")
    colour_filter = request.args.get("colour", "")
    availability = request.args.get("availability", "")
    try:
        page = int(request.args.get("page", 1))
    except (TypeError, ValueError):
        page = 1

    items = get_supervisor_inventory_list(
        search=search,
        category_id=category_id,
        size_label=size_filter,
        colour=colour_filter,
        availability=availability,
    )
    rop_map = {r["variant_id"]: r for r in calculate_reorder_recommendations()}
    for it in items:
        rop = rop_map.get(it["variant_id"])
        it["recommended_rop"] = rop["recommended_reorder_point"] if rop else it["reorder_level"]
        it["needs_reorder"] = rop["needs_reorder"] if rop else False
        it["rop_explanation"] = rop["explanation"] if rop else ""

    per_page = 15
    total_items = len(items)
    total_pages = max((total_items + per_page - 1) // per_page, 1)
    page = min(max(page, 1), total_pages)
    paged_items = items[(page - 1) * per_page : page * per_page]

    totals = fetch_records(
        """
        SELECT
            COALESCE(SUM(on_hand_quantity), 0),
            COALESCE(SUM(reserved_quantity), 0),
            COALESCE(SUM(on_hand_quantity - reserved_quantity), 0)
        FROM inventory
        """
    )[0]
    res_counts = fetch_records(
        """
        SELECT
            COUNT(*) FILTER (WHERE reservation_status = 'Active'),
            COUNT(*) FILTER (WHERE reservation_status = 'Active' AND expires_at IS NOT NULL AND expires_at <= CURRENT_TIMESTAMP + interval '48 hours')
        FROM stock_reservations
        """
    )[0]
    control_metrics = {
        "total_physical": int(totals[0]),
        "total_reserved": int(totals[1]),
        "total_available": int(totals[2]),
        "active_reservations": int(res_counts[0]),
        "expiring_reservations": int(res_counts[1]),
        "low_stock_count": len([x for x in items if 0 < x["available_quantity"] <= x["reorder_level"]]),
        "out_of_stock_count": len([x for x in items if x["available_quantity"] <= 0]),
        "reorder_count": len([x for x in items if x["needs_reorder"]]),
    }

    return render_template(
        "supervisor_uniforms.html",
        uniforms=paged_items,
        page=page,
        total_pages=total_pages,
        metrics=control_metrics,
        categories=get_categories(active_only=False),
        size_options=get_all_size_labels(),
        search=search,
        category_id=category_id,
        size_filter=size_filter,
        colour_filter=colour_filter,
        availability=availability,
    )


@supervisor_bp.route("/reservations")
@supervisor_required
def reservations():
    filter_mode = request.args.get("filter", "all")
    return render_template(
        "supervisor_reservations.html",
        reservations=get_reservations_list(filter_mode=filter_mode),
        filter_mode=filter_mode,
    )


@supervisor_bp.route("/reservations/<int:reservation_id>/release", methods=["POST"])
@supervisor_required
def release_stock_reservation(reservation_id):
    reason = request.form.get("reason", "")
    target_req_status = request.form.get("target_status", "Cancelled")
    ok, msg = release_reservation(
        reservation_id=reservation_id,
        actor_user_id=session.get("user_id"),
        reason=reason,
        new_request_status=target_req_status,
    )
    flash(msg, "success" if ok else "error")
    if not ok:
        return redirect(url_for("supervisor.reservations")), 400
    return redirect(url_for("supervisor.reservations"))


@supervisor_bp.route("/reservations/expire-due", methods=["POST"])
@supervisor_required
def expire_due():
    res = expire_due_reservations(batch_size=50, dry_run=False, actor_user_id=session.get("user_id"))
    flash(f"Expired {res['expired_count']} due reservation(s).", "success")
    return redirect(url_for("supervisor.reservations"))


@supervisor_bp.route("/api/sizes/<int:category_id>")
@supervisor_required
def api_sizes_by_category(category_id):
    return jsonify(sizes=get_size_options_by_category(category_id, active_only=True))


@supervisor_bp.route("/uniforms/add", methods=["GET", "POST"])
@supervisor_required
def add_uniform():
    categories = get_categories(active_only=True)
    selected_cat_id = request.form.get("category_id") or (str(categories[0]["id"]) if categories else "")
    sizes_for_cat = get_size_options_by_category(selected_cat_id) if selected_cat_id else []

    if request.method == "POST":
        uploaded_path, img_err = _save_uploaded_image(request.files.get("image_file"))
        if img_err:
            flash(img_err, "error")
            return render_template(
                "supervisor_add_uniform.html",
                categories=categories,
                sizes=sizes_for_cat,
                selected_cat_id=selected_cat_id,
                form=request.form,
            ), 400

        image_url = uploaded_path or _sanitize_image_url(request.form.get("image_url"))
        product_code = request.form.get("product_code", "")
        product_name = request.form.get("product_name", "")
        description = request.form.get("description", "")
        colour = request.form.get("colour", "Standard")
        measurement_info = request.form.get("measurement_info", "")
        initial_stock = request.form.get("initial_stock", "0")
        reorder_level = request.form.get("reorder_level", "5")
        active = request.form.get("active", "1") == "1"

        selected_size_ids = request.form.getlist("size_option_ids")
        if not selected_size_ids and request.form.get("size_option_id"):
            selected_size_ids = [request.form.get("size_option_id")]

        variants_data = []
        size_map = {str(s["id"]): s["size_label"] for s in sizes_for_cat}
        custom_sku = (request.form.get("sku") or "").strip()

        for idx, sid in enumerate(selected_size_ids):
            if custom_sku and len(selected_size_ids) == 1:
                sku_val = custom_sku
            elif custom_sku:
                sku_val = f"{custom_sku}-{size_map.get(str(sid), sid)}"
            else:
                sku_val = ""
            variants_data.append({
                "size_option_id": sid,
                "colour": colour,
                "sku": sku_val,
                "measurement_info": measurement_info,
                "initial_stock": request.form.get(f"stock_{sid}", initial_stock),
                "reorder_level": reorder_level,
                "active": active,
            })

        ok, msg, _ = create_product_with_variants(
            product_code=product_code,
            product_name=product_name,
            category_id=selected_cat_id,
            description=description,
            image_url=image_url,
            active=active,
            variants_data=variants_data,
            performed_by=session.get("user_id"),
        )
        if not ok:
            flash(msg, "error")
            return render_template(
                "supervisor_add_uniform.html",
                categories=categories,
                sizes=sizes_for_cat,
                selected_cat_id=selected_cat_id,
                form=request.form,
            ), 400

        flash(msg, "success")
        return redirect(url_for("supervisor.uniforms"))

    return render_template(
        "supervisor_add_uniform.html",
        categories=categories,
        sizes=sizes_for_cat,
        selected_cat_id=selected_cat_id,
        form={},
    )


@supervisor_bp.route("/uniforms/<int:variant_id>/edit", methods=["GET", "POST"])
@supervisor_required
def edit_uniform(variant_id):
    detail = get_variant_detail(variant_id)
    if detail is None:
        flash("Uniform variant not found.", "error")
        return redirect(url_for("supervisor.uniforms"))

    categories = get_categories(active_only=True)
    sizes_for_cat = get_size_options_by_category(detail["category_id"], active_only=True)

    if request.method == "POST":
        uploaded_path, img_err = _save_uploaded_image(request.files.get("image_file"))
        if img_err:
            flash(img_err, "error")
            return render_template(
                "supervisor_edit_uniform.html",
                detail=detail,
                categories=categories,
                sizes=sizes_for_cat,
            ), 400

        image_url = uploaded_path or _sanitize_image_url(request.form.get("image_url"))
        ok, msg = update_product_and_variant_metadata(
            variant_id=variant_id,
            product_name=request.form.get("product_name", ""),
            category_id=request.form.get("category_id", detail["category_id"]),
            description=request.form.get("description", ""),
            image_url=image_url,
            product_active=request.form.get("product_active", "1") == "1",
            sku=request.form.get("sku", ""),
            colour=request.form.get("colour", "Standard"),
            measurement_info=request.form.get("measurement_info", ""),
            variant_active=request.form.get("variant_active", "1") == "1",
            reorder_level=request.form.get("reorder_level", detail["reorder_level"]),
        )
        flash(msg, "success" if ok else "error")
        if ok:
            return redirect(url_for("supervisor.uniforms"))
        return render_template(
            "supervisor_edit_uniform.html",
            detail=detail,
            categories=categories,
            sizes=sizes_for_cat,
        ), 400

    return render_template(
        "supervisor_edit_uniform.html",
        detail=detail,
        categories=categories,
        sizes=sizes_for_cat,
    )


@supervisor_bp.route("/uniforms/<int:variant_id>/stock", methods=["POST"])
@supervisor_required
def adjust_stock(variant_id):
    operation = request.form.get("operation", "RESTOCK")
    raw_qty = request.form.get("delta", "0")
    reason = request.form.get("reason", "")

    try:
        qty = int(raw_qty)
    except (TypeError, ValueError):
        flash("Stock adjustment quantity must be a whole number.", "error")
        return redirect(url_for("supervisor.edit_uniform", variant_id=variant_id))

    if operation == "RESTOCK" and qty <= 0:
        flash("Restock quantity must be positive.", "error")
        return redirect(url_for("supervisor.edit_uniform", variant_id=variant_id))

    ok, msg = adjust_variant_stock(
        variant_id=variant_id,
        delta=qty,
        transaction_type=operation,
        reason=reason,
        performed_by=session.get("user_id"),
    )
    flash(msg, "success" if ok else "error")
    return redirect(url_for("supervisor.edit_uniform", variant_id=variant_id))


@supervisor_bp.route("/uniforms/product/<int:product_id>/add-variant", methods=["POST"])
@supervisor_required
def add_variant(product_id):
    fallback_variant_id = request.form.get("return_variant_id")
    ok, msg, new_vid = add_variant_to_product(
        product_id=product_id,
        size_option_id=request.form.get("size_option_id"),
        sku=request.form.get("sku", ""),
        colour=request.form.get("colour", "Standard"),
        measurement_info=request.form.get("measurement_info", ""),
        initial_stock=request.form.get("initial_stock", 0),
        reorder_level=request.form.get("reorder_level", 5),
        active=True,
        performed_by=session.get("user_id"),
    )
    flash(msg, "success" if ok else "error")
    target_vid = new_vid if ok and new_vid else fallback_variant_id
    if target_vid:
        return redirect(url_for("supervisor.edit_uniform", variant_id=target_vid))
    return redirect(url_for("supervisor.uniforms"))


@supervisor_bp.route("/sizes")
@supervisor_required
def sizes():
    categories = get_categories(active_only=False)
    selected_cat_id = request.args.get("category_id") or (str(categories[0]["id"]) if categories else "")
    size_list = get_size_options_by_category(selected_cat_id, active_only=False) if selected_cat_id else []
    return render_template(
        "supervisor_sizes.html",
        categories=categories,
        selected_cat_id=selected_cat_id,
        size_options=size_list,
        size_charts=get_category_size_charts(),
    )


@supervisor_bp.route("/sizes/add", methods=["POST"])
@supervisor_required
def add_size():
    category_id = request.form.get("category_id", "")
    ok, msg, _ = add_custom_size_option(
        category_id=category_id,
        size_label=request.form.get("size_label", ""),
        sizing_system=request.form.get("sizing_system", "Custom"),
        sort_order=request.form.get("sort_order", 100),
    )
    flash(msg, "success" if ok else "error")
    return redirect(url_for("supervisor.sizes", category_id=category_id))


@supervisor_bp.route("/sizes/<int:size_id>/toggle", methods=["POST"])
@supervisor_required
def toggle_size(size_id):
    category_id = request.form.get("category_id", "")
    ok, msg = toggle_size_option(size_id)
    flash(msg, "success" if ok else "error")
    return redirect(url_for("supervisor.sizes", category_id=category_id))


@supervisor_bp.route("/requests")
@supervisor_required
def requests():
    dept_filter = request.args.get("department_id", "")
    date_filter = request.args.get("date", "")
    cat_filter = request.args.get("category_id", "")
    status_filter = request.args.get("status", "all")
    return render_template(
        "supervisor_requests.html",
        requests=get_supervisor_requests_list(
            department_id=dept_filter,
            date_filter=date_filter,
            category_id=cat_filter,
            status_filter=status_filter,
        ),
        departments=get_departments(),
        categories=get_categories(active_only=False),
        dept_filter=dept_filter,
        date_filter=date_filter,
        cat_filter=cat_filter,
        status_filter=status_filter,
    )


@supervisor_bp.route("/requests/<int:request_id>/review", methods=["POST"])
@supervisor_required
def review_request(request_id):
    success, message = review_uniform_request(request_id, performed_by=session.get("user_id"))
    flash(message, "success" if success else "error")
    return redirect(url_for("supervisor.requests"))


@supervisor_bp.route("/requests/<int:request_id>/approve", methods=["POST"])
@supervisor_required
def approve_request(request_id):
    success, message = approve_uniform_request(request_id, performed_by=session.get("user_id"))
    flash(message, "success" if success else "error")
    if not success:
        return redirect(url_for("supervisor.requests")), 400
    return redirect(url_for("supervisor.requests"))


@supervisor_bp.route("/requests/<int:request_id>/reject", methods=["POST"])
@supervisor_required
def reject_request(request_id):
    reason = request.form.get("rejection_reason") or request.form.get("reason", "")
    success, message = reject_uniform_request(request_id, performed_by=session.get("user_id"), reason=reason)
    flash(message, "success" if success else "error")
    if not success:
        return redirect(url_for("supervisor.requests")), 400
    return redirect(url_for("supervisor.requests"))


@supervisor_bp.route("/requests/<int:request_id>/timeline")
@supervisor_required
def request_timeline(request_id):
    timeline = get_request_timeline(request_id, viewer_user_id=session.get("user_id"), viewer_role="Store Supervisor")
    if not timeline:
        flash("Request not found.", "error")
        return redirect(url_for("supervisor.requests"))
    return render_template("request_timeline.html", timeline=timeline, back_url=url_for("supervisor.requests"), base_template="supervisor_base.html")


@supervisor_bp.route("/uniform-processing")
@supervisor_required
def uniform_processing():
    return render_template(
        "supervisor_uniform_processing.html",
        processing=get_uniform_processing_list(),
    )


@supervisor_bp.route("/uniform-processing/<int:request_id>/issue", methods=["POST"])
@supervisor_required
def issue_request(request_id):
    success, message = issue_uniform_request(request_id, performed_by=session.get("user_id"))
    flash(message, "success" if success else "error")
    if not success:
        return redirect(url_for("supervisor.uniform_processing")), 400
    return redirect(url_for("supervisor.uniform_processing"))


@supervisor_bp.route("/uniform-processing/<int:request_id>/complete", methods=["POST"])
@supervisor_required
def complete_request(request_id):
    success, message = complete_uniform_request(request_id, performed_by=session.get("user_id"))
    flash(message, "success" if success else "error")
    return redirect(url_for("supervisor.uniform_processing"))


@supervisor_bp.route("/history")
@supervisor_required
def history():
    date_filter = request.args.get("date", "")
    status_filter = request.args.get("status", "all")
    return render_template(
        "supervisor_history.html",
        history=get_supervisor_request_history(date_filter, status_filter),
        date_filter=date_filter,
        status_filter=status_filter,
        status_options=["all", "Pending", "Under Review", "Approved", "Rejected", "Issued", "Completed"],
    )


_QR_VERIFY_FAILURES = {}


def _check_qr_rate_limit(actor_id):
    now = time.time()
    hist = [t for t in _QR_VERIFY_FAILURES.get(actor_id, []) if now - t < 60]
    _QR_VERIFY_FAILURES[actor_id] = hist
    return len(hist) < 20


@supervisor_bp.route("/qr-distribution")
@supervisor_required
def qr_distribution():
    return render_template(
        "supervisor_qr_distribution.html",
        verified_card=None,
        raw_credential="",
        issuance_method="QR_SCAN",
        receipt=None,
    )


@supervisor_bp.route("/qr-distribution/verify", methods=["POST"])
@supervisor_required
def qr_distribution_verify():
    actor_id = session.get("user_id")
    if not _check_qr_rate_limit(actor_id):
        flash("Too many failed QR verification attempts. Please wait one minute and try again.", "error")
        return (
            render_template(
                "supervisor_qr_distribution.html",
                verified_card=None,
                raw_credential="",
                issuance_method="MANUAL_CODE",
                receipt=None,
            ),
            429,
        )

    raw_cred = (request.form.get("credential") or "").strip()
    method = (request.form.get("issuance_method") or "MANUAL_CODE").strip()
    if method not in ("QR_SCAN", "MANUAL_CODE"):
        method = "MANUAL_CODE"

    qr_file = request.files.get("qr_image")
    if not raw_cred and qr_file and qr_file.filename:
        decoded = decode_qr_image_bytes(qr_file.read())
        if not decoded:
            _QR_VERIFY_FAILURES.setdefault(actor_id, []).append(time.time())
            flash("Unable to decode a valid QR code from the uploaded image.", "error")
            return (
                render_template(
                    "supervisor_qr_distribution.html",
                    verified_card=None,
                    raw_credential="",
                    issuance_method="QR_SCAN",
                    receipt=None,
                ),
                400,
            )
        raw_cred = decoded
        method = "QR_SCAN"

    ok, msg, card = verify_collection_credential(raw_cred)
    if not ok:
        _QR_VERIFY_FAILURES.setdefault(actor_id, []).append(time.time())
        flash(msg, "error")
        return (
            render_template(
                "supervisor_qr_distribution.html",
                verified_card=None,
                raw_credential="",
                issuance_method=method,
                receipt=None,
            ),
            400,
        )

    flash(msg, "success")
    return render_template(
        "supervisor_qr_distribution.html",
        verified_card=card,
        raw_credential=raw_cred,
        issuance_method=method,
        receipt=None,
    )


@supervisor_bp.route("/qr-distribution/confirm", methods=["POST"])
@supervisor_required
def qr_distribution_confirm():
    raw_cred = (request.form.get("credential") or "").strip()
    method = (request.form.get("issuance_method") or "QR_SCAN").strip()
    ok, msg, receipt = confirm_qr_issuance(
        raw_token=raw_cred,
        supervisor_user_id=session.get("user_id"),
        issuance_method=method,
    )
    flash(msg, "success" if ok else "error")
    if not ok:
        return (
            render_template(
                "supervisor_qr_distribution.html",
                verified_card=None,
                raw_credential="",
                issuance_method=method,
                receipt=None,
            ),
            400,
        )
    return render_template(
        "supervisor_qr_distribution.html",
        verified_card=None,
        raw_credential="",
        issuance_method=method,
        receipt=receipt,
    )


@supervisor_bp.route("/receipts/<int:request_id>")
@supervisor_required
def view_receipt(request_id):
    receipt = get_receipt_by_request(request_id)
    if not receipt:
        flash("Distribution receipt not found.", "error")
        return redirect(url_for("supervisor.qr_distribution")), 404
    return render_template(
        "distribution_receipt.html",
        receipt=receipt,
        back_url=url_for("supervisor.qr_distribution"),
        base_template="supervisor_base.html",
    )


@supervisor_bp.route("/procurement", methods=["GET", "POST"])
@supervisor_required
def procurement():
    if request.method == "POST":
        action = request.form.get("action", "")
        if action == "create_po":
            ok, msg, _ = create_purchase_order(
                supplier_id=request.form.get("supplier_id", ""),
                items_payload=[{
                    "variant_id": request.form.get("variant_id", ""),
                    "ordered_quantity": request.form.get("ordered_quantity", "1"),
                    "unit_price": request.form.get("unit_price", "0"),
                    "tax_rate": request.form.get("tax_rate", "0"),
                }],
                created_by=session.get("user_id"),
                expected_delivery_date=request.form.get("expected_delivery_date"),
                notes=request.form.get("notes", ""),
                submit_for_approval=request.form.get("submit_for_approval") == "1",
            )
        elif action in ("Pending Approval", "Ordered", "Cancelled"):
            ok, msg = transition_purchase_order(
                po_id=request.form.get("po_id", ""),
                target_status=action,
                actor_user_id=session.get("user_id"),
                actor_role="Store Supervisor",
            )
        elif action == "receive_item":
            ok, msg, _ = receive_goods(
                po_id=request.form.get("po_id", ""),
                items_payload=[{
                    "po_item_id": request.form.get("po_item_id", ""),
                    "delivered_quantity": request.form.get("delivered_quantity", "0"),
                    "accepted_quantity": request.form.get("accepted_quantity", "0"),
                    "rejected_quantity": request.form.get("rejected_quantity", "0"),
                    "inspection_notes": request.form.get("inspection_notes", ""),
                }],
                actor_user_id=session.get("user_id"),
                supplier_delivery_ref=request.form.get("supplier_delivery_ref", ""),
                idempotency_key=request.form.get("idempotency_key") or None,
            )
        else:
            ok, msg = False, "Unsupported procurement action."
        flash(msg, "success" if ok else "error")
        return redirect(url_for("supervisor.procurement"))

    pos = list_purchase_orders()
    for po in pos:
        po["items"] = get_purchase_order_items(po["id"])
    return render_template(
        "supervisor_procurement.html",
        recommendations=calculate_reorder_recommendations(),
        suppliers=list_suppliers(active_only=True),
        supplier_products=list_supplier_products(),
        purchase_orders=pos,
    )


@supervisor_bp.route("/returns-exchanges", methods=["GET", "POST"])
@supervisor_required
def returns_exchanges():
    if request.method == "POST":
        action = request.form.get("action", "")
        uid = session.get("user_id")
        if action in ("Approved", "Rejected", "Received"):
            ok, msg = review_return_request(request.form.get("return_id", ""), action, uid)
        elif action == "inspect_return":
            ok, msg = inspect_and_complete_return(
                return_id=request.form.get("return_id", ""),
                condition=request.form.get("physical_condition", ""),
                inspection_result=request.form.get("inspection_result", ""),
                actor_id=uid,
            )
        elif action in ("RELEASE", "DISPOSE"):
            ok, msg = dispose_or_release_quarantine(
                quarantine_id=request.form.get("quarantine_id", ""),
                action=action,
                qty=request.form.get("quantity", "0"),
                notes=request.form.get("notes", ""),
                actor_id=uid,
            )
        elif action == "approve_exchange":
            ok, msg = approve_exchange_request(request.form.get("exchange_id", ""), uid)
        elif action == "issue_exchange":
            ok, msg = issue_exchange_request(request.form.get("exchange_id", ""), uid)
        else:
            ok, msg = False, "Unsupported action."
        flash(msg, "success" if ok else "error")
        return redirect(url_for("supervisor.returns_exchanges"))

    return render_template(
        "supervisor_returns_exchanges.html",
        returns=list_returns(),
        quarantine=list_quarantined_inventory(),
        exchanges=list_exchanges(),
        conditions=RETURN_CONDITIONS,
    )


# --- Approvals & policies (shared with the Administrator workspace) ---

@supervisor_bp.route("/approvals", methods=["GET", "POST"])
@supervisor_required
def po_approvals():
    from controllers.admin_controller import procurement_approvals_view
    return procurement_approvals_view("supervisor.po_approvals", "supervisor_base.html", "Store Supervisor")


@supervisor_bp.route("/exceptions", methods=["GET", "POST"])
@supervisor_required
def exceptions():
    from controllers.admin_controller import exceptions_view
    return exceptions_view("supervisor.exceptions", "supervisor_base.html")


@supervisor_bp.route("/policies", methods=["GET", "POST"])
@supervisor_required
def policies():
    from controllers.admin_controller import policies_view
    return policies_view("supervisor.policies", "supervisor_base.html", url_for("supervisor.api_policy_preview"))


@supervisor_bp.route("/api/policies/preview")
@supervisor_required
def api_policy_preview():
    from models.eligibility_model import preview_affected_employees
    return jsonify(preview_affected_employees(request.args.get("department_id", ""), request.args.get("designation_id", "")))

@supervisor_bp.route("/suppliers", methods=["GET", "POST"])
@supervisor_required
def suppliers():
    from controllers.admin_controller import suppliers_view
    return suppliers_view("supervisor.suppliers", "supervisor_base.html")