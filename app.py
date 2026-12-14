import os
import secrets

from dotenv import load_dotenv
from flask import Flask
from sqlalchemy.engine import URL

from models import db
from controllers.main_controller import main_bp
from controllers.db_controller import db_bp
from controllers.auth_controller import auth_bp
from controllers.dashboard_controller import dashboard_bp
from controllers.supervisor_controller import supervisor_bp
from controllers.staff_controller import staff_bp


load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))


def create_app():
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    app.config["SECRET_KEY"] = os.getenv("SECRET_KEY") or secrets.token_hex(32)

    pg_user = os.getenv("POSTGRES_USER", "postgres")
    pg_password = os.getenv("POSTGRES_PASSWORD", "")
    pg_host = os.getenv("POSTGRES_HOST", "localhost")
    pg_port = int(os.getenv("POSTGRES_PORT", "5001"))
    pg_db = os.getenv("POSTGRES_DB", "uniform_distribution")

    app.config["SQLALCHEMY_DATABASE_URI"] = URL.create(
        drivername="postgresql+psycopg",
        username=pg_user,
        password=pg_password,
        host=pg_host,
        port=pg_port,
        database=pg_db,
    )
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    db.init_app(app)
    app.register_blueprint(main_bp)
    app.register_blueprint(db_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(supervisor_bp)
    app.register_blueprint(staff_bp)
    return app


app = create_app()


if __name__ == "__main__":
    app_port = int(os.getenv("APP_PORT", "5000"))
    app.run(host="0.0.0.0", port=app_port, debug=True)
