from flask import Blueprint, flash, jsonify, redirect, render_template, request, session, url_for

from controllers.auth_helpers import admin_required
from models.admin_model import (
    VALID_EMP_STATUSES,
    VALID_EMP_TYPES,
    VALID_ROLES,
    change_employee_status,
    create_department,
    create_designation,
    create_employee_account,
    delete_department,
    get_admin_dashboard_stats,
    get_all_users_overview,
    get_departments,
    get_designations,
    get_employee_detail,
    get_employee_status_history,
    get_employees_paginated,
    toggle_department_status,
    toggle_designation_status,
    update_department,
    update_employee_account,
)

from models import fetch_records
from models.audit_model import get_audit_logs_paginated
from services.qr_service import get_distribution_analytics
from services.procurement_service import (
    create_supplier,
    list_purchase_orders,
    list_supplier_products,
    list_suppliers,
    map_supplier_product,
    transition_purchase_order,
)
from services.return_exchange_service import get_return_exchange_policy, update_return_exchange_policy
from services.reconciliation_service import run_reconciliation_checks
from services.reorder_service import calculate_reorder_recommendations
from services.reservation_service import get_reservations_list
from models.catalog_model import get_categories
from models.eligibility_model import (
    assign_eligibility_rule,
    create_policy,
    get_eligibility_rules,
    get_policies,
    preview_affected_employees,
    toggle_policy_status,
)
from models.entitlement_model import get_exception_requests
from services.entitlement_service import review_exception_request

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/dashboard")
@admin_required
def dashboard():
    stats = get_admin_dashboard_stats()
    return render_template("admin_dashboard.html", stats=stats)


@admin_bp.route("/employees")
@admin_required
def employees():
    search = request.args.get("search", "")
    department_id = request.args.get("department_id", "")
    designation_id = request.args.get("designation_id", "")
    status_filter = request.args.get("status", "")
    emp_type = request.args.get("employment_type", "")
    try:
        page = int(request.args.get("page", 1))
    except (TypeError, ValueError):
        page = 1

    directory = get_employees_paginated(
        search=search,
        department_id=department_id,
        designation_id=designation_id,
        employment_status=status_filter,
        employment_type=emp_type,
        page=page,
        per_page=10,
    )
    return render_template(
        "admin_employees.html",
        directory=directory,
        departments=get_departments(),
        designations=get_designations(department_id=department_id),
        search=search,
        department_id=department_id,
        designation_id=designation_id,
        status_filter=status_filter,
        emp_type=emp_type,
        status_options=VALID_EMP_STATUSES,
        type_options=VALID_EMP_TYPES,
    )


@admin_bp.route("/api/designations/<int:department_id>")
@admin_required
def api_designations_by_dept(department_id):
    return jsonify(designations=get_designations(department_id=department_id, active_only=True))


@admin_bp.route("/employees/add", methods=["GET", "POST"])
@admin_required
def add_employee():
    active_depts = get_departments(status_filter="active")
    selected_dept = request.form.get("department_id", "")
    desigs = get_designations(department_id=selected_dept, active_only=True) if selected_dept else []

    if request.method == "POST":
        ok, msg, _ = create_employee_account(
            full_name=request.form.get("full_name", ""),
            email=request.form.get("email", ""),
            password=request.form.get("password", ""),
            employee_code=request.form.get("employee_code", ""),
            role=request.form.get("role", "Staff Member"),
            department_id=request.form.get("department_id") or None,
            designation_id=request.form.get("designation_id") or None,
            phone_number=request.form.get("phone_number", ""),
            joining_date=request.form.get("joining_date", ""),
            employment_type=request.form.get("employment_type", "Permanent"),
            created_by_user_id=session.get("user_id"),
        )
        if not ok:
            flash(msg, "error")
            return render_template(
                "admin_add_employee.html",
                departments=active_depts,
                designations=desigs,
                role_options=VALID_ROLES,
                type_options=VALID_EMP_TYPES,
                form=request.form,
            ), 400
        flash(msg, "success")
        return redirect(url_for("admin.employees"))

    return render_template(
        "admin_add_employee.html",
        departments=active_depts,
        designations=desigs,
        role_options=VALID_ROLES,
        type_options=VALID_EMP_TYPES,
        form={},
    )


@admin_bp.route("/employees/<int:emp_id>/edit", methods=["GET", "POST"])
@admin_required
def edit_employee(emp_id):
    detail = get_employee_detail(emp_id)
    if not detail:
        flash("Employee not found.", "error")
        return redirect(url_for("admin.employees"))

    active_depts = get_departments(status_filter="active")
    dept_for_desigs = request.form.get("department_id") if request.method == "POST" else detail["department_id"]
    desigs = get_designations(department_id=dept_for_desigs, active_only=True) if dept_for_desigs else []

    if request.method == "POST":
        ok, msg = update_employee_account(
            emp_id=emp_id,
            full_name=request.form.get("full_name", ""),
            employee_code=request.form.get("employee_code", ""),
            role=request.form.get("role", detail["role"]),
            department_id=request.form.get("department_id") or None,
            designation_id=request.form.get("designation_id") or None,
            phone_number=request.form.get("phone_number", ""),
            joining_date=request.form.get("joining_date", ""),
            employment_type=request.form.get("employment_type", detail["employment_type"]),
        )
        if not ok:
            flash(msg, "error")
            return render_template(
                "admin_edit_employee.html",
                detail=detail,
                departments=active_depts,
                designations=desigs,
                role_options=VALID_ROLES,
                type_options=VALID_EMP_TYPES,
            ), 400
        flash(msg, "success")
        return redirect(url_for("admin.employee_details", emp_id=emp_id))

    return render_template(
        "admin_edit_employee.html",
        detail=detail,
        departments=active_depts,
        designations=desigs,
        role_options=VALID_ROLES,
        type_options=VALID_EMP_TYPES,
    )


@admin_bp.route("/employees/<int:emp_id>/details")
@admin_required
def employee_details(emp_id):
    detail = get_employee_detail(emp_id)
    if not detail:
        flash("Employee not found.", "error")
        return redirect(url_for("admin.employees"))
    history = get_employee_status_history(emp_id)
    return render_template("admin_employee_details.html", detail=detail, history=history)


@admin_bp.route("/employees/<int:emp_id>/status", methods=["POST"])
@admin_required
def update_employee_status(emp_id):
    new_status = request.form.get("new_status", "")
    reason = request.form.get("reason", "")
    ok, msg = change_employee_status(
        emp_id=emp_id,
        new_status=new_status,
        reason=reason,
        changed_by_user_id=session.get("user_id"),
    )
    flash(msg, "success" if ok else "error")
    if not ok:
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify(ok=False, message=msg), 400
        detail = get_employee_detail(emp_id)
        if not detail:
            return redirect(url_for("admin.employees")), 404
        return render_template(
            "admin_employee_details.html",
            detail=detail,
            history=get_employee_status_history(emp_id),
        ), 400
    return redirect(url_for("admin.employee_details", emp_id=emp_id))


@admin_bp.route("/departments", methods=["GET", "POST"])
@admin_required
def departments():
    if request.method == "POST":
        action = request.form.get("action", "create")
        if action == "create":
            ok, msg, _ = create_department(
                code=request.form.get("department_code", ""),
                name=request.form.get("department_name", ""),
                description=request.form.get("description", ""),
            )
            flash(msg, "success" if ok else "error")
            if not ok:
                return render_template(
                    "admin_departments.html",
                    departments=get_departments(request.args.get("status", "")),
                    status_filter=request.args.get("status", ""),
                ), 400
        elif action == "edit":
            ok, msg = update_department(
                dept_id=request.form.get("department_id"),
                name=request.form.get("department_name", ""),
                description=request.form.get("description", ""),
            )
            flash(msg, "success" if ok else "error")
        elif action == "toggle":
            ok, msg = toggle_department_status(request.form.get("department_id"))
            flash(msg, "success" if ok else "error")
        elif action == "delete":
            ok, msg = delete_department(request.form.get("department_id"))
            flash(msg, "success" if ok else "error")
        return redirect(url_for("admin.departments"))

    status_filter = request.args.get("status", "")
    return render_template(
        "admin_departments.html",
        departments=get_departments(status_filter=status_filter),
        status_filter=status_filter,
    )


@admin_bp.route("/designations", methods=["GET", "POST"])
@admin_required
def designations():
    if request.method == "POST":
        action = request.form.get("action", "create")
        if action == "create":
            ok, msg, _ = create_designation(
                department_id=request.form.get("department_id", ""),
                designation_name=request.form.get("designation_name", ""),
            )
            flash(msg, "success" if ok else "error")
            if not ok:
                return render_template(
                    "admin_designations.html",
                    departments=get_departments(),
                    designations=get_designations(request.args.get("department_id", "")),
                    department_id=request.args.get("department_id", ""),
                ), 400
        elif action == "toggle":
            ok, msg = toggle_designation_status(request.form.get("designation_id"))
            flash(msg, "success" if ok else "error")
        return redirect(url_for("admin.designations"))

    dept_filter = request.args.get("department_id", "")
    return render_template(
        "admin_designations.html",
        departments=get_departments(),
        designations=get_designations(department_id=dept_filter),
        department_id=dept_filter,
    )


@admin_bp.route("/users")
@admin_required
def users():
    return render_template("admin_users.html", users=get_all_users_overview())


@admin_bp.route("/policies", methods=["GET", "POST"])
def policies():
    # Operational page: lives in the Store Manager workspace now.
    return redirect(url_for("supervisor.policies", **request.args), code=307)


def _render_policies(base_template, preview_url, status=200):
    return render_template(
        "admin_policies.html",
        policies=get_policies(),
        rules=get_eligibility_rules(),
        categories=get_categories(active_only=True),
        departments=get_departments(status_filter="active"),
        designations=get_designations(active_only=True),
        base_template=base_template,
        preview_url=preview_url,
    ), status


def policies_view(endpoint, base_template, preview_url):
    """Shared by the Administrator and Store Manager workspaces."""
    if request.method == "POST":
        action = request.form.get("action", "create_policy")
        if action == "create_policy":
            ok, msg, _ = create_policy(
                policy_name=request.form.get("policy_name", ""),
                category_id=request.form.get("category_id", ""),
                maximum_quantity=request.form.get("maximum_quantity", ""),
                renewal_period_months=request.form.get("renewal_period_months", ""),
                unit_of_measure=request.form.get("unit_of_measure", "Pieces"),
                effective_from=request.form.get("effective_from", ""),
                effective_until=request.form.get("effective_until", ""),
                created_by=session.get("user_id"),
            )
            flash(msg, "success" if ok else "error")
            if not ok:
                return _render_policies(base_template, preview_url, 400)
        elif action == "toggle_policy":
            ok, msg = toggle_policy_status(request.form.get("policy_id"))
            flash(msg, "success" if ok else "error")
        elif action == "assign_rule":
            ok, msg, _ = assign_eligibility_rule(
                department_id=request.form.get("department_id", ""),
                policy_id=request.form.get("policy_id", ""),
                designation_id=request.form.get("designation_id") or None,
                product_id=request.form.get("product_id") or None,
                is_eligible=request.form.get("is_eligible", "1") == "1",
            )
            flash(msg, "success" if ok else "error")
            if not ok:
                return _render_policies(base_template, preview_url, 400)
        return redirect(url_for(endpoint))

    return _render_policies(base_template, preview_url)


@admin_bp.route("/api/policies/preview")
def api_policy_preview():
    # Operational page: lives in the Store Manager workspace now.
    return redirect(url_for("supervisor.api_policy_preview", **request.args), code=307)


@admin_bp.route("/exceptions", methods=["GET", "POST"])
def exceptions():
    # Operational page: lives in the Store Manager workspace now.
    return redirect(url_for("supervisor.exceptions", **request.args), code=307)


def exceptions_view(endpoint, base_template):
    """Shared by the Administrator and Store Manager workspaces."""
    if request.method == "POST":
        exc_id = request.form.get("exception_id", "")
        decision = request.form.get("decision", "")
        notes = request.form.get("review_notes", "")
        ok, msg = review_exception_request(
            exc_id=exc_id,
            decision=decision,
            review_notes=notes,
            admin_user_id=session.get("user_id"),
        )
        flash(msg, "success" if ok else "error")
        if not ok:
            return render_template("admin_exceptions.html", exceptions=get_exception_requests(), base_template=base_template), 400
        return redirect(url_for(endpoint))

    return render_template("admin_exceptions.html", exceptions=get_exception_requests(), base_template=base_template)


@admin_bp.route("/audit-logs")
@admin_required
def audit_logs():
    search = request.args.get("search", "")
    date_from = request.args.get("date_from", "")
    date_to = request.args.get("date_to", "")
    action = request.args.get("action", "")
    entity_type = request.args.get("entity_type", "")
    actor_user_id = request.args.get("actor_user_id", "")
    try:
        page = int(request.args.get("page", 1))
    except (TypeError, ValueError):
        page = 1

    logs = get_audit_logs_paginated(
        search=search,
        date_from=date_from,
        date_to=date_to,
        action=action,
        entity_type=entity_type,
        actor_user_id=actor_user_id,
        page=page,
        per_page=15,
    )
    return render_template(
        "admin_audit_logs.html",
        logs=logs,
        users=get_all_users_overview(),
        search=search,
        date_from=date_from,
        date_to=date_to,
        action=action,
        entity_type=entity_type,
        actor_user_id=actor_user_id,
    )


@admin_bp.route("/reports")
@admin_required
def reports():
    try:
        page = int(request.args.get("page", 1))
    except (TypeError, ValueError):
        page = 1
    per_page = 15

    dept_reserved = fetch_records(
        "SELECT department_name, active_reservation_count, total_reserved_units FROM public.v_reserved_stock_by_department"
    )
    stock_util = fetch_records(
        """
        SELECT category_name, SUM(on_hand_quantity), SUM(reserved_quantity), SUM(available_quantity)
        FROM public.v_inventory_availability
        GROUP BY category_name
        ORDER BY category_name
        """
    )
    total_tx = int(fetch_records("SELECT COUNT(*) FROM inventory_transactions")[0][0])
    total_pages = max((total_tx + per_page - 1) // per_page, 1)
    page = min(max(page, 1), total_pages)
    offset = (page - 1) * per_page

    tx_rows = fetch_records(
        """
        SELECT it.id, v.sku, p.product_name, it.transaction_type,
               it.delta, it.quantity_before, it.quantity_after,
               it.reserved_delta, it.reserved_before, it.reserved_after,
               it.reason, COALESCE(u.name, 'System'), it.created_at
        FROM inventory_transactions it
        JOIN uniform_variants v ON v.id = it.variant_id
        JOIN uniform_products p ON p.id = v.product_id
        LEFT JOIN users u ON u.id = it.performed_by
        ORDER BY it.created_at DESC, it.id DESC
        LIMIT :lim OFFSET :off
        """,
        {"lim": per_page, "off": offset},
    )

    return render_template(
        "admin_reports.html",
        stock_util=[{"category": r[0], "physical": int(r[1]), "reserved": int(r[2]), "available": int(r[3])} for r in stock_util],
        dept_reserved=[{"department": r[0], "count": int(r[1]), "units": int(r[2])} for r in dept_reserved],
        expired_res=get_reservations_list("expired"),
        released_res=get_reservations_list("released"),
        recommendations=calculate_reorder_recommendations(),
        reconciliation=run_reconciliation_checks(),
        dist_analytics=get_distribution_analytics(),
        tx_rows=[
            {
                "id": r[0], "sku": r[1], "product_name": r[2], "tx_type": r[3],
                "delta": int(r[4]), "before": int(r[5]), "after": int(r[6]),
                "res_delta": int(r[7]), "res_before": int(r[8]), "res_after": int(r[9]),
                "reason": r[10] or "—", "actor": r[11],
                "created_at": r[12].strftime("%Y-%m-%d %H:%M") if r[12] else "",
            }
            for r in tx_rows
        ],
        page=page,
        total_pages=total_pages,
    )


@admin_bp.route("/suppliers", methods=["GET", "POST"])
def suppliers():
    # Operational page: lives in the Store Manager workspace now.
    return redirect(url_for("supervisor.suppliers", **request.args), code=307)


def suppliers_view(endpoint, base_template):
    """Supplier master and supplier-product mapping (Store Manager workspace)."""
    if request.method == "POST":
        action = request.form.get("action", "create_supplier")
        if action == "create_supplier":
            ok, msg, _ = create_supplier(
                supplier_code=request.form.get("supplier_code", ""),
                supplier_name=request.form.get("supplier_name", ""),
                contact_person=request.form.get("contact_person", ""),
                email=request.form.get("email", ""),
                phone=request.form.get("phone", ""),
                address=request.form.get("address", ""),
                tax_registration_id=request.form.get("tax_registration_id", ""),
            )
        else:
            ok, msg, _ = map_supplier_product(
                supplier_id=request.form.get("supplier_id", ""),
                variant_id=request.form.get("variant_id", ""),
                unit_price=request.form.get("unit_price", "0"),
                supplier_sku=request.form.get("supplier_sku", ""),
                lead_time_days=request.form.get("lead_time_days", "7"),
                moq=request.form.get("minimum_order_quantity", "1"),
            )
        flash(msg, "success" if ok else "error")
        if not ok:
            variants = fetch_records(
                "SELECT v.id, v.sku, p.product_name, so.size_label FROM uniform_variants v "
                "JOIN uniform_products p ON p.id=v.product_id JOIN size_options so ON so.id=v.size_option_id WHERE v.active=TRUE ORDER BY v.sku"
            )
            return render_template("admin_suppliers.html", suppliers=list_suppliers(), supplier_products=list_supplier_products(), variants=variants, base_template=base_template), 400
        return redirect(url_for(endpoint))

    variants = fetch_records(
        "SELECT v.id, v.sku, p.product_name, so.size_label FROM uniform_variants v "
        "JOIN uniform_products p ON p.id=v.product_id JOIN size_options so ON so.id=v.size_option_id WHERE v.active=TRUE ORDER BY v.sku"
    )
    return render_template("admin_suppliers.html", suppliers=list_suppliers(), supplier_products=list_supplier_products(), variants=variants, base_template=base_template)


@admin_bp.route("/procurement", methods=["GET", "POST"])
def procurement():
    # Operational page: lives in the Store Manager workspace now.
    return redirect(url_for("supervisor.po_approvals", **request.args), code=307)


def procurement_approvals_view(endpoint, base_template, actor_role):
    """Purchase order approvals and return/exchange policy; shared with the Store Manager workspace."""
    if request.method == "POST":
        action = request.form.get("action", "")
        if action in ("Approved", "Cancelled"):
            ok, msg = transition_purchase_order(
                po_id=request.form.get("po_id", ""),
                target_status=action,
                actor_user_id=session.get("user_id"),
                actor_role=actor_role,
            )
        elif action == "update_policy":
            ok, msg = update_return_exchange_policy(
                allow_credit=request.form.get("allow_credit") == "1",
                allow_cross_product=request.form.get("allow_cross_product") == "1",
                actor_id=session.get("user_id"),
            )
        else:
            ok, msg = False, "Unsupported action."
        flash(msg, "success" if ok else "error")
        return redirect(url_for(endpoint)), (302 if ok else 400)

    return render_template(
        "admin_procurement.html",
        purchase_orders=list_purchase_orders(),
        policy=get_return_exchange_policy(),
        base_template=base_template,
    )
