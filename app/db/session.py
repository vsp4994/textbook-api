"""A SQLAlchemy Session is a short-lived database transaction, not a login session."""

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

engine = create_engine(get_settings().database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db():
    # Each request gets its own session; closing rolls back unfinished transactions.
    with SessionLocal() as db:
        yield db


def lock_user(db: Session, user_id: str):
    from app.db.models import User

    # All refresh/snapshot writers lock the same row, including separate API workers.
    return db.get(User, user_id, with_for_update=True, populate_existing=True)
