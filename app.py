import hmac
import os
import secrets
import uuid

from dotenv import load_dotenv
from flask import Flask, abort, g, has_request_context, request, session
from sqlalchemy import event, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from models import db
from controllers.main_controller import main_bp
from controllers.db_controller import db_bp
from controllers.auth_controller import auth_bp
from controllers.demo_sandbox_controller import demo_bp
from controllers.admin_controller import admin_bp
from controllers.supervisor_controller import supervisor_bp
from controllers.staff_controller import staff_bp


load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))


def _build_database_uri():
    database_url = (os.getenv("DATABASE_URL") or "").strip()
    if database_url:
        if database_url.startswith("postgres://"):
            return database_url.replace("postgres://", "postgresql+psycopg://", 1)
        if database_url.startswith("postgresql://"):
            return database_url.replace("postgresql://", "postgresql+psycopg://", 1)
        return database_url

    pg_user = os.getenv("POSTGRES_USER", "postgres")
    pg_password = os.getenv("POSTGRES_PASSWORD", "")
    pg_host = os.getenv("POSTGRES_HOST", "localhost")
    pg_port = int(os.getenv("POSTGRES_PORT", "5001"))
    pg_db = os.getenv("POSTGRES_DB", "uniform_distribution")

    return URL.create(
        drivername="postgresql+psycopg",
        username=pg_user,
        password=pg_password,
        host=pg_host,
        port=pg_port,
        database=pg_db,
    )


def _get_csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_hex(32)
        session["_csrf_token"] = token
    return token


def _set_pg_actor_context(sa_session, transaction, connection):
    """Apply actor/workspace context to each new transaction (one round trip)."""
    if has_request_context():
        if g.pop("_skip_after_begin_once", False):
            return  # context applied inline by the session-account query
        uid = session.get("user_id")
        corr_id = getattr(g, "correlation_id", "") or ""
        eff_ws = getattr(g, "effective_workspace", "") or ""
        on_behalf = getattr(g, "on_behalf_of_user_id", None)
        obh = str(on_behalf) if on_behalf is not None else ""
        connection.execute(
            text(
                "SELECT set_config('app.actor_user_id', :uid, TRUE), "
                "set_config('app.correlation_id', :cid, TRUE), "
                "set_config('app.effective_workspace', :ews, TRUE), "
                "set_config('app.on_behalf_of_user_id', :obh, TRUE)"
            ),
            {"uid": str(uid) if uid is not None else "", "cid": corr_id, "ews": eff_ws, "obh": obh},
        )
        g._pg_ws_ctx = (eff_ws, obh)


def create_app():
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    app.config["SECRET_KEY"] = os.getenv("SECRET_KEY") or secrets.token_hex(32)
    app.config["SQLALCHEMY_DATABASE_URI"] = _build_database_uri()
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    # pool_pre_ping costs one extra network round trip on every request (~300 ms to a remote
    # Supabase pooler). Recycling connections before the pooler's idle timeout avoids stale
    # connections without that cost; set DB_POOL_PRE_PING=true to restore pinging.
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
        "pool_pre_ping": os.getenv("DB_POOL_PRE_PING", "false").lower() == "true",
        "pool_recycle": int(os.getenv("DB_POOL_RECYCLE", "280")),
        "pool_use_lifo": True,
        "pool_size": 2,
        "max_overflow": 2,
    }
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 3600  # avoid per-page revalidation of CSS/JS/images
    app.config["CSRF_ENABLED"] = True
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

    if os.getenv("PYTEST_CURRENT_TEST"):
        app.config["DEMO_MODE"] = False
    else:
        app.config["DEMO_MODE"] = os.getenv("DEMO_MODE", "true").lower() == "true"

    # Local-only passwordless Staff Member entry by real Employee ID; never enable in production.
    app.config["LOCAL_EMPLOYEE_ID_ACCESS"] = (
        os.getenv("LOCAL_EMPLOYEE_ID_ACCESS", "false").lower() == "true"
        and not os.getenv("RENDER")
        and not os.getenv("PYTEST_CURRENT_TEST")
    )

    db.init_app(app)

    if not event.contains(Session, "after_begin", _set_pg_actor_context):
        event.listen(Session, "after_begin", _set_pg_actor_context)

    @app.url_defaults
    def _static_cache_bust(endpoint, values):
        # Version static URLs by file mtime so cached CSS/JS refresh immediately after a change.
        if endpoint == "static" and "filename" in values and "v" not in values:
            try:
                values["v"] = int(os.stat(os.path.join(app.static_folder, values["filename"])).st_mtime)
            except OSError:
                pass

    @app.context_processor
    def inject_csrf_token():
        from models.audit_model import get_unread_notification_count
        from controllers.auth_helpers import get_workspace_ui_context

        ws_ctx = get_workspace_ui_context(app)
        notif_uid = ws_ctx.get("acting_employee_user_id") or session.get("user_id")
        pre = g.get("_unread_notifications")  # computed in this request by the account query
        if notif_uid and pre is not None and pre[0] == notif_uid:
            unread = pre[1]
        else:
            unread = get_unread_notification_count(notif_uid) if notif_uid else 0
        return {
            "csrf_token": _get_csrf_token,
            "unread_notifications_count": unread,
            **ws_ctx,
        }

    @app.before_request
    def verify_csrf():
        g.correlation_id = uuid.uuid4().hex
        if not app.config.get("CSRF_ENABLED", True):
            return None
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            expected = session.get("_csrf_token") or ""
            provided = request.form.get("csrf_token") or request.headers.get("X-CSRFToken") or ""
            if not expected or not provided or not hmac.compare_digest(expected, provided):
                abort(400, description="CSRF token missing or invalid.")
        return None

    app.register_blueprint(main_bp)
    app.register_blueprint(db_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(demo_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(supervisor_bp)
    app.register_blueprint(staff_bp)
    return app


app = create_app()


if __name__ == "__main__":
    app_port = int(os.getenv("PORT") or os.getenv("APP_PORT", "5000"))
    debug_mode = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=app_port, debug=debug_mode)
