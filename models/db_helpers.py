from sqlalchemy import text
from models import db


def execute_query(query, params=None):
    try:
        result = db.session.execute(text(query), params or {})
        db.session.commit()
        return result
    except Exception:
        db.session.rollback()
        raise


def insert_record(query, params=None):
    try:
        result = db.session.execute(text(query), params or {})
        inserted_id = result.scalar() if result.returns_rows else getattr(result, "lastrowid", None)
        db.session.commit()
        return inserted_id
    except Exception:
        db.session.rollback()
        raise


def update_record(query, params=None):
    try:
        result = db.session.execute(text(query), params or {})
        db.session.commit()
        return result.rowcount
    except Exception:
        db.session.rollback()
        raise


def delete_record(query, params=None):
    try:
        result = db.session.execute(text(query), params or {})
        db.session.commit()
        return result.rowcount
    except Exception:
        db.session.rollback()
        raise


def fetch_records(query, params=None):
    return db.session.execute(text(query), params or {}).all()
