"""Encrypt recoverable provider secrets; hash opaque session credentials."""

import hashlib
import json
import secrets
from datetime import UTC, datetime

from cryptography.fernet import Fernet

from app.core.config import get_settings


def now() -> datetime:
    return datetime.now(UTC)


def random_token() -> str:
    return secrets.token_urlsafe(32)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def encrypt(value: str) -> str:
    return (
        Fernet(get_settings().token_encryption_key.get_secret_value().encode())
        .encrypt(value.encode())
        .decode()
    )


def decrypt(value: str) -> str:
    return (
        Fernet(get_settings().token_encryption_key.get_secret_value().encode())
        .decrypt(value.encode())
        .decode()
    )


def encrypt_json(value: dict) -> str:
    return encrypt(json.dumps(value))
