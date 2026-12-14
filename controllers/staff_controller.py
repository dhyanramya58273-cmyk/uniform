from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from controllers.auth_helpers import staff_required
from models.uniform_model import SIZE_OPTIONS, STATUS_OPTIONS, get_uniform_records, get_uniform_by_id
from models.staff_model import (
    get_staff_dashboard_stats,
    get_current_uniform_request_status,
    get_uniform_options_for_request,
    validate_uniform_request_form,
    insert_uniform_request,
    get_staff_my_requests,
    get_staff_request_history,
)

staff_bp = Blueprint("staff", __name__, url_prefix="/staff")


@staff_bp.route("/dashboard")
@staff_required
def dashboard():
    user_id = session["user_id"]
    return render_template(
        "staff_dashboard.html",
        stats=get_staff_dashboard_stats(user_id),
        current_requests=get_current_uniform_request_status(user_id),
        user_name=session["user_name"],
    )


@staff_bp.route("/browse-uniforms")
@staff_required
def browse_uniforms():
    search = request.args.get("search", "")
    size_filter = request.args.get("size", "")
    status_filter = request.args.get("status")
    if status_filter is None:
        status_filter = "Active"
    uniforms = get_uniform_records(search, size_filter, status_filter)
    return render_template(
        "staff_browse_uniforms.html",
        uniforms=uniforms,
        search=search,
        size_filter=size_filter,
        status_filter=status_filter,
        size_options=SIZE_OPTIONS,
    )


@staff_bp.route("/uniforms/<int:uniform_id>/request", methods=["GET", "POST"])
@staff_required
def request_uniform(uniform_id):
    uniform = get_uniform_by_id(uniform_id)
    requestable = uniform and uniform["status"] in ("Active", "Available") and uniform["quantity"] > 0
    if not requestable:
        flash("Selected uniform is not available.", "error")
        return redirect(url_for("staff.browse_uniforms"))

    if request.method == "POST":
        valid, error = validate_uniform_request_form(request.form)
        if not valid:
            flash(error, "error")
            return render_template(
                "staff_request_uniform.html",
                uniform_options=get_uniform_options_for_request(),
                selected_uniform_id=uniform_id,
                reason=request.form.get("request_reason", ""),
            ), 400
        insert_uniform_request(session["user_id"], uniform_id, request.form["request_reason"])
        flash("Uniform request submitted successfully.", "success")
        return redirect(url_for("staff.my_requests"))

    return render_template(
        "staff_request_uniform.html",
        uniform_options=get_uniform_options_for_request(),
        selected_uniform_id=uniform_id,
        reason="",
    )


@staff_bp.route("/my-requests")
@staff_required
def my_requests():
    return render_template(
        "staff_my_requests.html",
        requests=get_staff_my_requests(session["user_id"]),
    )


@staff_bp.route("/history")
@staff_required
def history():
    date_filter = request.args.get("date", "")
    status_filter = request.args.get("status", "all")
    return render_template(
        "staff_history.html",
        history=get_staff_request_history(session["user_id"], date_filter, status_filter),
        date_filter=date_filter,
        status_filter=status_filter,
        status_options=["all", "Pending", "Under Review", "Approved", "Rejected", "Issued", "Completed"],
    )
