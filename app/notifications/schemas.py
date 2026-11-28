"""Validate subscriptions before they can become outbound server requests."""

import base64
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import get_settings


def decode_key(value: str) -> bytes:
    return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)


class PushKeys(BaseModel):
    model_config = ConfigDict(extra="forbid")
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)

    @field_validator("p256dh")
    @classmethod
    def valid_public_key(cls, value: str) -> str:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decode_key(value))
        return value

    @field_validator("auth")
    @classmethod
    def valid_auth_secret(cls, value: str) -> str:
        if len(decode_key(value)) != 16:
            raise ValueError("Push auth secret must contain 16 bytes")
        return value


class PushSubscription(BaseModel):
    model_config = ConfigDict(extra="forbid")
    endpoint: str = Field(max_length=4096)
    keys: PushKeys
    expirationTime: float | None = None

    @field_validator("endpoint")
    @classmethod
    def allowed_push_service(cls, value: str) -> str:
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or url.hostname not in get_settings().push_allowed_hosts
            or url.port not in (None, 443)
            or url.username
            or url.password
            or url.fragment
        ):
            raise ValueError("Unsupported push provider endpoint")
        return value


class SubscriptionWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subscription: PushSubscription
    timezone: str = Field(default="Europe/Paris", max_length=100)
    hour: int = Field(default=8, ge=0, le=23)
    minute: int = Field(default=0, ge=0, le=59)

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError:
            raise ValueError("Use an IANA timezone such as Europe/Paris") from None
        return value
