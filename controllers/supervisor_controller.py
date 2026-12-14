from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from controllers.auth_helpers import supervisor_required
from models.supervisor_model import (
    get_supervisor_dashboard_stats, get_recent_uniform_requests,
    get_supervisor_requests_list, get_uniform_processing_list,
    review_uniform_request, approve_uniform_request, reject_uniform_request,
    issue_uniform_request, complete_uniform_request,
    get_supervisor_request_history,
)
from models.uniform_model import (
    SIZE_OPTIONS, CATEGORY_OPTIONS, STATUS_OPTIONS,
    validate_uniform_form, insert_uniform_record, get_uniform_records,
    get_uniform_by_id, update_uniform_record, delete_uniform_record,
)

supervisor_bp = Blueprint("supervisor", __name__, url_prefix="/supervisor")


@supervisor_bp.route("/dashboard")
@supervisor_required
def dashboard():
    stats = get_supervisor_dashboard_stats()
    recent_requests = get_recent_uniform_requests(5)
    return render_template(
        "supervisor_dashboard.html",
        stats=stats,
        recent_requests=recent_requests,
    )


@supervisor_bp.route("/uniforms")
@supervisor_required
def uniforms():
    search = request.args.get("search", "")
    size_filter = request.args.get("size", "")
    status_filter = request.args.get("status", "")
    uniforms_list = get_uniform_records(search, size_filter, status_filter)
    return render_template(
        "supervisor_uniforms.html",
        uniforms=uniforms_list,
        search=search,
        size_filter=size_filter,
        status_filter=status_filter,
        size_options=SIZE_OPTIONS,
    )


@supervisor_bp.route("/uniforms/add", methods=["GET", "POST"])
@supervisor_required
def add_uniform():
    if request.method == "POST":
        valid, error = validate_uniform_form(request.form)
        if not valid:
            flash(error, "error")
            return render_template(
                "supervisor_add_uniform.html",
                size_options=SIZE_OPTIONS,
                category_options=CATEGORY_OPTIONS,
                status_options=STATUS_OPTIONS,
                form=request.form,
            ), 400
        insert_uniform_record(
            request.form["uniform_name"],
            request.form["size"],
            request.form["category"],
            request.form["quantity"],
            request.form["status"],
        )
        flash("Uniform added successfully.", "success")
        return redirect(url_for("supervisor.uniforms"))
    return render_template(
        "supervisor_add_uniform.html",
        size_options=SIZE_OPTIONS,
        category_options=CATEGORY_OPTIONS,
        status_options=STATUS_OPTIONS,
        form={},
    )


@supervisor_bp.route("/uniforms/<int:uniform_id>/edit", methods=["GET", "POST"])
@supervisor_required
def edit_uniform(uniform_id):
    uniform = get_uniform_by_id(uniform_id)
    if uniform is None:
        flash("Uniform not found.", "error")
        return redirect(url_for("supervisor.uniforms"))
    if request.method == "POST":
        valid, error = validate_uniform_form(request.form, exclude_uniform_id=uniform_id)
        if not valid:
            flash(error, "error")
            return render_template(
                "supervisor_edit_uniform.html",
                uniform=request.form,
                size_options=SIZE_OPTIONS,
                category_options=CATEGORY_OPTIONS,
                status_options=STATUS_OPTIONS,
            ), 400
        update_uniform_record(
            uniform_id,
            request.form["uniform_name"],
            request.form["size"],
            request.form["category"],
            request.form["quantity"],
            request.form["status"],
        )
        flash("Uniform updated successfully.", "success")
        return redirect(url_for("supervisor.uniforms"))
    return render_template(
        "supervisor_edit_uniform.html",
        uniform=uniform,
        size_options=SIZE_OPTIONS,
        category_options=CATEGORY_OPTIONS,
        status_options=STATUS_OPTIONS,
    )


@supervisor_bp.route("/uniforms/<int:uniform_id>/delete", methods=["POST"])
@supervisor_required
def delete_uniform(uniform_id):
    success, message = delete_uniform_record(uniform_id)
    flash(message, "success" if success else "error")
    return redirect(url_for("supervisor.uniforms"))


@supervisor_bp.route("/requests")
@supervisor_required
def requests():
    return render_template(
        "supervisor_requests.html",
        requests=get_supervisor_requests_list(),
    )


@supervisor_bp.route("/requests/<int:request_id>/review", methods=["POST"])
@supervisor_required
def review_request(request_id):
    success, message = review_uniform_request(request_id)
    flash(message, "success" if success else "error")
    return redirect(url_for("supervisor.requests"))


@supervisor_bp.route("/requests/<int:request_id>/approve", methods=["POST"])
@supervisor_required
def approve_request(request_id):
    success, message = approve_uniform_request(request_id)
    flash(message, "success" if success else "error")
    return redirect(url_for("supervisor.requests"))


@supervisor_bp.route("/requests/<int:request_id>/reject", methods=["POST"])
@supervisor_required
def reject_request(request_id):
    success, message = reject_uniform_request(request_id)
    flash(message, "success" if success else "error")
    return redirect(url_for("supervisor.requests"))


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
    success, message = issue_uniform_request(request_id)
    flash(message, "success" if success else "error")
    return redirect(url_for("supervisor.uniform_processing"))


@supervisor_bp.route("/uniform-processing/<int:request_id>/complete", methods=["POST"])
@supervisor_required
def complete_request(request_id):
    success, message = complete_uniform_request(request_id)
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
