import uuid
from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for

from controllers.auth_helpers import get_effective_employee_user_id, staff_required
from models.audit_model import (
    get_notifications_paginated,
    get_unread_notification_count,
    mark_all_notifications_read,
    mark_notification_read,
)
from models.entitlement_model import EXCEPTION_TYPES, create_exception_request, get_exception_requests
from services.entitlement_service import get_catalog_eligibility_context, get_catalog_eligibility_contexts
from services.qr_service import (
    generate_collection_pass,
    get_employee_collection_passes,
    get_receipt_by_request,
)
from services.return_exchange_service import (
    RETURN_REASONS,
    get_employee_issued_uniforms,
    list_exchanges,
    list_returns,
    submit_exchange_request,
    submit_return_request,
)
from services.request_service import get_request_timeline
from models.catalog_model import (
    get_all_size_labels,
    get_categories,
    get_category_size_charts,
    get_browse_reference_data,
    get_size_options_by_category,
    get_staff_catalog_products,
    get_variant_detail,
)
from models.profile_model import (
    get_employee_profile_by_user_id,
    get_employee_size_profiles,
    get_preferred_sizes_map,
    save_employee_size_preference,
    update_own_profile,
)
from models.staff_model import (
    cancel_staff_request,
    create_variant_request,
    get_current_uniform_request_status,
    get_staff_dashboard_stats,
    get_staff_my_requests,
    get_staff_request_history,
    get_variant_options_for_request,
)

staff_bp = Blueprint("staff", __name__, url_prefix="/staff")


@staff_bp.route("/dashboard")
@staff_required
def dashboard():
    user_id = get_effective_employee_user_id()
    display_name = (
        g.acting_employee_record["full_name"]
        if getattr(g, "acting_employee_record", None)
        else session["user_name"]
    )
    return render_template(
        "staff_dashboard.html",
        stats=get_staff_dashboard_stats(user_id),
        current_requests=get_current_uniform_request_status(user_id),
        user_name=display_name,
    )


@staff_bp.route("/browse-uniforms")
@staff_required
def browse_uniforms():
    search = request.args.get("search", "")
    category_id = request.args.get("category_id", "")
    size_filter = request.args.get("size", "")
    eligible_only = request.args.get("eligible_only", "") == "1"
    in_stock_only = request.args.get("in_stock", "") == "1"

    products = get_staff_catalog_products(
        search=search,
        category_id=category_id,
        size_label=size_filter,
    )
    emp_uid = get_effective_employee_user_id()
    preferred_map = get_preferred_sizes_map(emp_uid)
    elig_map = get_catalog_eligibility_contexts(emp_uid, products)
    filtered_products = []
    for product in products:
        elig_ctx = elig_map[(int(product["product_id"]), int(product["category_id"]))]
        product["eligibility"] = elig_ctx
        if eligible_only and not elig_ctx["eligible"]:
            continue
        if in_stock_only and product["total_available"] <= 0:
            continue

        pref = preferred_map.get(product["category_id"])
        product["preferred_size_label"] = pref["size_label"] if pref else ""
        product["preferred_variant_id"] = None
        product["preferred_available"] = False
        if pref:
            for v in product["variants"]:
                if v["size_label"] == pref["size_label"] and v["is_requestable"]:
                    product["preferred_variant_id"] = v["variant_id"]
                    product["preferred_available"] = True
                    break
        filtered_products.append(product)

    ref_categories, ref_sizes, ref_charts = get_browse_reference_data()
    return render_template(
        "staff_browse_uniforms.html",
        products=filtered_products,
        categories=ref_categories,
        size_options=ref_sizes,
        size_charts=ref_charts,
        search=search,
        category_id=category_id,
        size_filter=size_filter,
        eligible_only=eligible_only,
        in_stock_only=in_stock_only,
        idempotency_key=uuid.uuid4().hex,
    )


@staff_bp.route("/profile", methods=["GET", "POST"])
@staff_required
def profile():
    user_id = get_effective_employee_user_id()
    if request.method == "POST":
        ok, msg = update_own_profile(
            user_id=user_id,
            full_name=request.form.get("full_name", ""),
            phone_number=request.form.get("phone_number", ""),
        )
        flash(msg, "success" if ok else "error")
        if ok:
            session["user_name"] = request.form.get("full_name", "").strip()
        return redirect(url_for("staff.profile"))

    emp_profile = get_employee_profile_by_user_id(user_id)
    size_profiles = get_employee_size_profiles(user_id)
    category_sizes = {
        sp["category_id"]: get_size_options_by_category(sp["category_id"], active_only=True)
        for sp in size_profiles
    }
    return render_template(
        "staff_profile.html",
        profile=emp_profile,
        size_profiles=size_profiles,
        category_sizes=category_sizes,
    )


@staff_bp.route("/profile/sizes", methods=["POST"])
@staff_required
def update_size_preference():
    ok, msg = save_employee_size_preference(
        user_id=get_effective_employee_user_id(),
        category_id=request.form.get("category_id", ""),
        size_option_id=request.form.get("size_option_id", ""),
        measurements=request.form.get("measurements", ""),
    )
    flash(msg, "success" if ok else "error")
    if not ok:
        return redirect(url_for("staff.profile")), 400
    return redirect(url_for("staff.profile"))


@staff_bp.route("/request", methods=["POST"])
@staff_required
def submit_catalog_request():
    variant_id = request.form.get("variant_id", "")
    quantity_requested = request.form.get("quantity_requested", "1")
    request_reason = request.form.get("request_reason", "")
    idempotency_key = request.form.get("idempotency_key") or None

    ok, msg, req_id = create_variant_request(
        user_id=get_effective_employee_user_id(),
        variant_id_raw=variant_id,
        quantity_raw=quantity_requested,
        request_reason=request_reason,
        idempotency_key=idempotency_key,
    )
    flash(msg, "success" if ok else "error")
    if ok:
        return redirect(url_for("staff.request_timeline", request_id=req_id))
    return redirect(url_for("staff.browse_uniforms"))


@staff_bp.route("/requests/<int:request_id>/cancel", methods=["POST"])
@staff_required
def cancel_request(request_id):
    ok, msg = cancel_staff_request(request_id, get_effective_employee_user_id())
    flash(msg, "success" if ok else "error")
    if not ok:
        return redirect(url_for("staff.my_requests")), 400
    return redirect(url_for("staff.my_requests"))


@staff_bp.route("/requests/<int:request_id>/timeline")
@staff_required
def request_timeline(request_id):
    timeline = get_request_timeline(request_id, viewer_user_id=get_effective_employee_user_id(), viewer_role="Staff Member")
    if timeline == "forbidden":
        flash("You are not authorized to view another employee's request.", "error")
        return redirect(url_for("staff.my_requests")), 403
    if not timeline:
        flash("Request not found.", "error")
        return redirect(url_for("staff.my_requests"))
    return render_template("request_timeline.html", timeline=timeline, back_url=url_for("staff.my_requests"), base_template="staff_base.html")


@staff_bp.route("/exceptions", methods=["GET", "POST"])
@staff_required
def exceptions():
    if request.method == "POST":
        ok, msg, _ = create_exception_request(
            user_id=get_effective_employee_user_id(),
            variant_id=request.form.get("variant_id", ""),
            requested_quantity=request.form.get("requested_quantity", "1"),
            exception_type=request.form.get("exception_type", ""),
            reason=request.form.get("reason", ""),
            original_request_id=request.form.get("original_request_id") or None,
        )
        flash(msg, "success" if ok else "error")
        if not ok:
            return render_template(
                "staff_exceptions.html",
                exceptions=get_exception_requests(user_id=get_effective_employee_user_id()),
                variant_options=get_variant_options_for_request(),
                exception_types=EXCEPTION_TYPES,
            ), 400
        return redirect(url_for("staff.exceptions"))

    return render_template(
        "staff_exceptions.html",
        exceptions=get_exception_requests(user_id=get_effective_employee_user_id()),
        variant_options=get_variant_options_for_request(),
        exception_types=EXCEPTION_TYPES,
    )


@staff_bp.route("/uniforms/<int:variant_id>/request", methods=["GET", "POST"])
@staff_required
def request_uniform(variant_id):
    variant = get_variant_detail(variant_id)
    requestable = (
        variant
        and variant["product_active"]
        and variant["variant_active"]
        and variant["available_quantity"] > 0
    )

    if request.method == "POST":
        selected_variant_id = request.form.get("variant_id") or str(variant_id)
        quantity_requested = request.form.get("quantity_requested", "1")
        request_reason = request.form.get("request_reason", "")

        ok, msg, _ = create_variant_request(
            user_id=get_effective_employee_user_id(),
            variant_id_raw=selected_variant_id,
            quantity_raw=quantity_requested,
            request_reason=request_reason,
        )
        if not ok:
            flash(msg, "error")
            return render_template(
                "staff_request_uniform.html",
                variant_options=get_variant_options_for_request(),
                selected_variant_id=int(selected_variant_id) if str(selected_variant_id).isdigit() else variant_id,
                quantity_requested=quantity_requested,
                reason=request_reason,
            ), 400
        flash(msg, "success")
        return redirect(url_for("staff.my_requests"))

    if not requestable:
        flash("Selected uniform variant is not available.", "error")
        return redirect(url_for("staff.browse_uniforms"))

    return render_template(
        "staff_request_uniform.html",
        variant_options=get_variant_options_for_request(),
        selected_variant_id=variant_id,
        quantity_requested=1,
        reason="",
    )


@staff_bp.route("/my-requests")
@staff_required
def my_requests():
    return render_template(
        "staff_my_requests.html",
        requests=get_staff_my_requests(get_effective_employee_user_id()),
    )


@staff_bp.route("/history")
@staff_required
def history():
    date_filter = request.args.get("date", "")
    status_filter = request.args.get("status", "all")
    return render_template(
        "staff_history.html",
        history=get_staff_request_history(get_effective_employee_user_id(), date_filter, status_filter),
        date_filter=date_filter,
        status_filter=status_filter,
        status_options=["all", "Pending", "Under Review", "Approved", "Rejected", "Issued", "Completed"],
    )


@staff_bp.route("/notifications")
@staff_required
def notifications():
    filter_mode = request.args.get("filter", "all")
    try:
        page = int(request.args.get("page", 1))
    except (TypeError, ValueError):
        page = 1
    notifs = get_notifications_paginated(get_effective_employee_user_id(), filter_mode=filter_mode, page=page, per_page=10)
    unread_count = get_unread_notification_count(get_effective_employee_user_id())
    return render_template(
        "staff_notifications.html",
        notifs=notifs,
        filter_mode=filter_mode,
        unread_count=unread_count,
    )


@staff_bp.route("/notifications/<int:notif_id>/read", methods=["POST"])
@staff_required
def read_notification(notif_id):
    ok = mark_notification_read(notif_id, get_effective_employee_user_id())
    if not ok:
        flash("Notification not found.", "error")
        return redirect(url_for("staff.notifications")), 404
    return redirect(url_for("staff.notifications"))


@staff_bp.route("/notifications/read-all", methods=["POST"])
@staff_required
def read_all_notifications():
    mark_all_notifications_read(get_effective_employee_user_id())
    flash("All notifications marked as read.", "success")
    return redirect(url_for("staff.notifications"))


@staff_bp.route("/collection-passes")
@staff_required
def collection_passes():
    uid = get_effective_employee_user_id()
    return render_template(
        "staff_collection_passes.html",
        passes=get_employee_collection_passes(uid),
        generated_pass=None,
    )


@staff_bp.route("/collection-passes/<int:request_id>/generate", methods=["POST"])
@staff_required
def generate_pass(request_id):
    uid = get_effective_employee_user_id()
    actor_uid = session.get("user_id")
    ok, msg, pass_payload = generate_collection_pass(
        request_id=request_id,
        actor_user_id=actor_uid,
        expected_owner_user_id=uid,
    )
    flash(msg, "success" if ok else "error")
    status_code = 200 if ok else 400
    return (
        render_template(
            "staff_collection_passes.html",
            passes=get_employee_collection_passes(uid),
            generated_pass=pass_payload,
        ),
        status_code,
    )


@staff_bp.route("/receipts/<int:request_id>")
@staff_required
def view_receipt(request_id):
    uid = get_effective_employee_user_id()
    receipt = get_receipt_by_request(request_id, viewer_user_id=uid, viewer_role="Staff Member")
    if receipt == "forbidden":
        flash("You are not authorized to view another employee's receipt.", "error")
        return redirect(url_for("staff.collection_passes")), 403
    if not receipt:
        flash("Distribution receipt not found.", "error")
        return redirect(url_for("staff.collection_passes")), 404
    return render_template(
        "distribution_receipt.html",
        receipt=receipt,
        back_url=url_for("staff.collection_passes"),
        base_template="staff_base.html",
    )


@staff_bp.route("/returns-exchanges", methods=["GET", "POST"])
@staff_required
def returns_exchanges():
    uid = get_effective_employee_user_id()
    if request.method == "POST":
        action = request.form.get("action", "")
        if action == "submit_return":
            ok, msg, _ = submit_return_request(
                user_id=uid,
                request_id=request.form.get("request_id", ""),
                returned_qty=request.form.get("returned_quantity", "1"),
                reason=request.form.get("reason", ""),
                idempotency_key=request.form.get("idempotency_key") or None,
            )
        elif action == "submit_exchange":
            ok, msg, _ = submit_exchange_request(
                user_id=uid,
                return_id=request.form.get("return_id", ""),
                replacement_variant_id=request.form.get("replacement_variant_id", ""),
                qty=request.form.get("exchange_quantity", "1"),
                reason=request.form.get("exchange_reason", ""),
                idempotency_key=request.form.get("idempotency_key") or None,
            )
        else:
            ok, msg = False, "Unsupported action."
        flash(msg, "success" if ok else "error")
        return redirect(url_for("staff.returns_exchanges"))

    from models import fetch_records
    all_variants = fetch_records(
        "SELECT v.id, v.sku, p.product_name, so.size_label FROM uniform_variants v "
        "JOIN uniform_products p ON p.id=v.product_id JOIN size_options so ON so.id=v.size_option_id WHERE v.active=TRUE ORDER BY p.product_name, so.sort_order"
    )
    return render_template(
        "staff_returns_exchanges.html",
        issued_uniforms=get_employee_issued_uniforms(uid),
        returns=list_returns(user_id=uid),
        exchanges=list_exchanges(user_id=uid),
        reasons=RETURN_REASONS,
        variants=[{"id": r[0], "sku": r[1], "product_name": r[2], "size_label": r[3]} for r in all_variants],
    )
