"""No test contacts Google or sends real notifications."""

import os
from datetime import timedelta

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

database_url = os.environ.get("TEST_DATABASE_URL", "sqlite://")
if database_url != "sqlite://" and not database_url.endswith("/textbook_test"):
    raise RuntimeError("Use a disposable database named textbook_test")
os.environ.update(
    ENVIRONMENT="development",
    DATABASE_URL=database_url,
    FRONTEND_URL="http://localhost:5173/textbook/",
    API_PUBLIC_URL="http://localhost:8000",
    GOOGLE_CLIENT_ID="test-client",
    GOOGLE_CLIENT_SECRET="test-secret",
    TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(),
    VAPID_PRIVATE_KEY="test-private",
    VAPID_PUBLIC_KEY="test-public",
    VAPID_SUBJECT="mailto:test@example.com",
)

from app.core.security import digest, encrypt, now  # noqa: E402
from app.db.models import Base, LoginSession, User  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture
def database(monkeypatch):
    options = (
        {"poolclass": StaticPool, "connect_args": {"check_same_thread": False}}
        if database_url == "sqlite://"
        else {}
    )
    engine = create_engine(database_url, **options)
    if database_url == "sqlite://":

        @event.listens_for(engine, "connect")
        def foreign_keys(connection, record):
            connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def override():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override
    monkeypatch.setattr("app.notifications.worker.SessionLocal", factory)
    with factory() as db:
        db.add(
            User(
                id="drive-user",
                google_sub="openid-user",
                display_name="Learner",
                email="test@example.com",
                credentials=encrypt("{}"),
            )
        )
        db.flush()
        db.add(
            LoginSession(
                token_hash=digest("browser-token"),
                user_id="drive-user",
                expires_at=now() + timedelta(days=10),
            )
        )
        db.commit()
    yield factory
    app.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def client(database):
    with TestClient(app) as client:
        client.cookies.set("textbook-session", "browser-token")
        client.headers.update(
            {
                "Origin": "http://localhost:5173",
                "X-Textbook-Request": "1",
                "X-Textbook-User": "drive-user",
            }
        )
        yield client


@pytest.fixture
def document():
    return {
        "version": 1,
        "documentId": "notebook",
        "updatedAt": "2026-09-15T06:00:00Z",
        "activeListId": "list",
        "syncMetadata": {"isDirty": True, "documentVersion": 1},
        "lists": [
            {
                "id": "list",
                "title": "Home",
                "categories": [
                    {
                        "id": "category",
                        "title": "Today",
                        "items": [
                            {
                                "id": "task",
                                "title": "Learn FastAPI",
                                "completed": False,
                                "starred": True,
                            }
                        ],
                        "subcategories": [],
                    }
                ],
            }
        ],
    }
