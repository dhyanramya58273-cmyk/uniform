from functools import wraps
from flask import redirect, url_for, session


def supervisor_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("auth.login"))
        if session.get("role") != "Store Supervisor":
            return redirect(url_for("staff.dashboard"))
        return view(*args, **kwargs)
    return wrapped


def staff_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("auth.login"))
        if session.get("role") != "Staff Member":
            return redirect(url_for("supervisor.dashboard"))
        return view(*args, **kwargs)
    return wrapped
