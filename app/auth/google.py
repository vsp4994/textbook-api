"""Google OAuth and token renewal. This module never returns tokens to the PWA."""

import json

import httpx
from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import Request
from google.oauth2 import id_token
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.security import decrypt, encrypt
from app.db.models import User

DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.appdata"
SCOPES = ["openid", "https://www.googleapis.com/auth/userinfo.email", DRIVE_SCOPE]


class BoundedGoogleRequest(Request):
    def __call__(self, *args, **kwargs):
        kwargs["timeout"] = 15
        return super().__call__(*args, **kwargs)


def make_flow(verifier: str) -> Flow:
    settings = get_settings()
    return Flow.from_client_config(
        {
            "web": {
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret.get_secret_value(),
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        },
        scopes=SCOPES,
        redirect_uri=settings.callback_url,
        code_verifier=verifier,
    )


def exchange_code(code: str, verifier: str, nonce: str) -> tuple[str, dict, Credentials]:
    flow = make_flow(verifier)
    flow.fetch_token(code=code, timeout=15)
    credentials = flow.credentials
    claims = id_token.verify_oauth2_token(
        credentials.id_token, BoundedGoogleRequest(), get_settings().google_client_id
    )
    if claims.get("nonce") != nonce or not claims.get("sub"):
        raise ApiError(400, "oauth_invalid", "Google sign-in could not be verified.")
    # Google returns a space-separated string, but OAuthlib normally parses it
    # into a list. Accept both representations before checking exact scope names.
    scope = flow.oauth2session.token.get("scope", [])
    if isinstance(scope, str):
        scope = scope.split()
    granted = (
        set(scope) if isinstance(scope, list) and all(isinstance(s, str) for s in scope) else set()
    )
    if DRIVE_SCOPE not in granted:
        raise ApiError(403, "drive_permission_missing", "Google Drive access was not granted.")
    with httpx.Client(timeout=15, follow_redirects=False) as client:
        response = client.get(
            "https://www.googleapis.com/drive/v3/about",
            params={"fields": "user(permissionId,displayName,emailAddress)"},
            headers={"Authorization": f"Bearer {credentials.token}"},
        )
        response.raise_for_status()
    profile = response.json()["user"]
    if not isinstance(profile.get("permissionId"), str):
        raise ApiError(502, "google_unavailable", "Google returned an incomplete profile.")
    return claims["sub"], profile, credentials


def access_token(db: Session, user: User, *, force: bool = False) -> str:
    """Caller must hold the user's row lock until the Drive operation finishes."""
    if user.reauth_required:
        raise ApiError(401, "google_reauth_required", "Please sign in to Google again.")
    settings = get_settings()
    saved = json.loads(decrypt(user.credentials))
    # Inject current server configuration so secret rotation doesn't require DB rewrites.
    saved["client_id"] = settings.google_client_id
    saved["client_secret"] = settings.google_client_secret.get_secret_value()
    credentials = Credentials.from_authorized_user_info(saved)
    if force or not credentials.valid:
        try:
            credentials.refresh(BoundedGoogleRequest())
        except RefreshError as error:
            detail = error.args[1] if len(error.args) > 1 else None
            if isinstance(detail, dict) and detail.get("error") == "invalid_grant":
                user.reauth_required = True
                db.commit()  # Persist the terminal state; do not loop on revoked credentials.
                raise ApiError(401, "google_reauth_required", "Please sign in again.") from None
            raise ApiError(
                503, "google_unavailable", "Google token renewal is unavailable."
            ) from None
        except TransportError:
            raise ApiError(503, "google_unavailable", "Google could not be reached.") from None
        user.credentials = encrypt(credentials.to_json(strip=["client_secret"]))
        db.flush()
    if not credentials.token:
        raise ApiError(401, "google_reauth_required", "Please sign in again.")
    return credentials.token
