from flask import Blueprint, redirect, url_for
from controllers.auth_helpers import supervisor_required, staff_required

dashboard_bp = Blueprint("dashboard", __name__)
