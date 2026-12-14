from flask import Blueprint, jsonify
from sqlalchemy import text
from models import db

db_bp = Blueprint("database", __name__)


@db_bp.route("/test-db")
def test_database():
    try:
        db.session.execute(text("SELECT 1"))
        return jsonify(status="success", message="Database Connected"), 200
    except Exception:
        db.session.rollback()
        return jsonify(
            status="error",
            message="Database Connection Failed",
        ), 500
