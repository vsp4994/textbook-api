"""Cookie authentication plus CSRF protection shared by authenticated routes."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, Request, Response
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.security import digest, now
from app.db.models import LoginSession
from app.db.session import get_db

Database = Annotated[Session, Depends(get_db)]


@dataclass(frozen=True)
class Principal:
    user_id: str
    session_hash: str


def set_session_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        settings.session_cookie,
        token,
        max_age=settings.session_days * 86400,
        secure=settings.secure_cookies,
        httponly=True,
        samesite="lax",
        path="/",
    )


def require_user(request: Request, response: Response, db: Database) -> Principal:
    settings = get_settings()
    # Requiring an exact Origin AND custom header prevents form/sibling-site CSRF.
    # All browser calls (including GETs) use fetch with this header and credentials.
    origin = request.headers.get("origin")
    # Same-origin GET requests may omit Origin; browsers still send Sec-Fetch-Site.
    same_origin_get = (
        request.method == "GET"
        and origin is None
        and settings.frontend_origin == settings.api_public_url.rstrip("/")
        and request.headers.get("sec-fetch-site") == "same-origin"
    )
    if (origin != settings.frontend_origin and not same_origin_get) or request.headers.get(
        "x-textbook-request"
    ) != "1":
        raise ApiError(403, "origin_rejected", "This request origin is not allowed.")
    raw_token = request.cookies.get(settings.session_cookie)
    if not raw_token:
        raise ApiError(401, "session_required", "Please sign in.")
    session = db.get(LoginSession, digest(raw_token))
    if session is None or session.expires_at <= now():
        raise ApiError(401, "session_required", "Please sign in.")
    # Sliding expiration avoids routine login prompts for an actively used installation.
    session.expires_at = now() + timedelta(days=settings.session_days)
    principal = Principal(session.user_id, session.token_hash)
    db.commit()
    set_session_cookie(response, raw_token)
    return principal


CurrentUser = Annotated[Principal, Depends(require_user)]
