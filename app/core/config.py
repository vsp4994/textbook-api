"""Read deployment configuration once; fail at startup for missing/unsafe secrets."""

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: Literal["development", "production"] = "development"
    database_url: str
    frontend_url: str
    api_public_url: str
    google_client_id: str
    google_client_secret: SecretStr
    token_encryption_key: SecretStr
    vapid_private_key: SecretStr
    vapid_public_key: str
    vapid_subject: str
    push_allowed_hosts: list[str] = [
        "fcm.googleapis.com",
        "updates.push.services.mozilla.com",
        "web.push.apple.com",
    ]
    session_days: int = 180
    max_body_bytes: int = 2_000_000

    @model_validator(mode="after")
    def validate_deployment(self):
        Fernet(self.token_encryption_key.get_secret_value().encode())
        for value in (self.frontend_url, self.api_public_url):
            url = urlsplit(value)
            if not url.hostname or url.username or url.password or url.query or url.fragment:
                raise ValueError("Use an absolute frontend/API URL without credentials or query")
            if self.environment == "production" and url.scheme != "https":
                raise ValueError("Production URLs must use HTTPS")
            if url.scheme not in ("http", "https"):
                raise ValueError("Unsupported URL scheme")
        if self.environment == "production" and not self.database_url.startswith("postgresql"):
            raise ValueError("Production requires PostgreSQL for cross-worker row locking")
        return self

    @property
    def frontend_origin(self) -> str:
        url = urlsplit(self.frontend_url)
        return f"{url.scheme}://{url.netloc}"

    @property
    def secure_cookies(self) -> bool:
        return self.environment == "production"

    @property
    def session_cookie(self) -> str:
        return "__Host-textbook-session" if self.secure_cookies else "textbook-session"

    @property
    def oauth_cookie(self) -> str:
        return "__Host-textbook-oauth" if self.secure_cookies else "textbook-oauth"

    @property
    def callback_url(self) -> str:
        return f"{self.api_public_url.rstrip('/')}/api/v1/auth/callback"


@lru_cache
def get_settings() -> Settings:
    return Settings()
