import base64
from datetime import datetime
from unittest.mock import patch

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from pydantic import ValidationError

from app.core.security import digest, encrypt_json
from app.db.models import Delivery, Subscription, User
from app.drive.schemas import AppDocument
from app.notifications.schemas import PushSubscription
from app.notifications.service import due_local_date, starred_titles
from app.notifications.worker import process_subscription


def push_payload():
    def encode(value):
        return base64.urlsafe_b64encode(value).rstrip(b"=").decode()

    key = ec.generate_private_key(ec.SECP256R1()).public_key()
    return {
        "endpoint": "https://fcm.googleapis.com/fcm/send/test",
        "keys": {
            "p256dh": encode(key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)),
            "auth": encode(b"0123456789abcdef"),
        },
    }


def test_push_endpoint_rejects_ssrf():
    payload = push_payload()
    for endpoint in (
        "http://127.0.0.1/x",
        "https://fcm.googleapis.com.evil.example/x",
        "https://fcm.googleapis.com:444/x",
        "https://user@fcm.googleapis.com/x",
    ):
        payload["endpoint"] = endpoint
        with pytest.raises(ValidationError):
            PushSubscription.model_validate(payload)


def test_reminder_time_follows_paris_daylight_saving():
    subscription = Subscription(timezone="Europe/Paris", hour=8, minute=0)
    assert due_local_date(subscription, datetime.fromisoformat("2026-07-01T06:00:00+00:00"))
    assert due_local_date(subscription, datetime.fromisoformat("2026-12-01T07:00:00+00:00"))
    assert due_local_date(subscription, datetime.fromisoformat("2026-12-01T06:00:00+00:00")) is None


def test_completed_starred_items_do_not_notify(document):
    model = AppDocument.model_validate(document)
    assert starred_titles(model) == ["Learn FastAPI"]
    model.lists[0].categories[0].items[0].completed = True
    assert starred_titles(model) == []


def test_subscription_repeated_registration_and_logout_cleanup(client, database):
    payload = {"subscription": push_payload(), "timezone": "Europe/Paris"}
    first = client.put("/api/v1/notifications/subscription", json=payload)
    assert first.status_code == 200
    assert client.put("/api/v1/notifications/subscription", json=payload).json() == first.json()
    client.post("/api/v1/auth/logout")
    with database() as db:
        assert db.get(Subscription, first.json()["id"]) is None


@pytest.mark.parametrize("result,expected", [("sent", "sent"), ("retry", "pending")])
def test_worker_deduplicates_or_schedules_retry(database, document, result, expected):
    instant = datetime.fromisoformat("2026-09-15T06:00:00+00:00")
    with database() as db:
        db.get(User, "drive-user").canonical_file_id = "file-a"
        db.add(
            Subscription(
                id="sub",
                user_id="drive-user",
                session_hash=digest("browser-token"),
                endpoint_hash="hash",
                payload=encrypt_json(push_payload()),
                timezone="Europe/Paris",
                hour=8,
                minute=0,
            )
        )
        db.commit()
    with (
        patch("app.notifications.worker.now", return_value=instant),
        patch(
            "app.notifications.worker.read_snapshot",
            return_value={"documents": [{"document": document}]},
        ),
        patch("app.notifications.worker.send_reminder", return_value=result) as sender,
    ):
        assert process_subscription("sub") == result
        assert process_subscription("sub") == "skipped"
        assert sender.call_count == 1
    with database() as db:
        assert db.query(Delivery).one().state == expected
