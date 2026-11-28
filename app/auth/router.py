"""Routes translate HTTP into auth operations; notebook data is untouched here."""

import secrets
from datetime import timedelta

from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select

from app.auth.dependencies import CurrentUser, Database, set_session_cookie
from app.auth.google import exchange_code, make_flow
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.security import decrypt, digest, encrypt, now, random_token
from app.db.models import LoginSession, OAuthAttempt, User

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.get("/login")
def login(db: Database):
    settings = get_settings()
    state, browser, verifier, nonce = (random_token() for _ in range(4))
    url, _ = make_flow(verifier).authorization_url(
        state=state,
        nonce=nonce,
        access_type="offline",
        prompt="consent",
    )
    db.add(
        OAuthAttempt(
            state_hash=digest(state),
            browser_hash=digest(browser),
            verifier=encrypt(verifier),
            nonce=nonce,
            expires_at=now() + timedelta(minutes=10),
        )
    )
    db.commit()
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(
        settings.oauth_cookie,
        browser,
        max_age=600,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/",
    )
    return response


@router.get("/callback")
def callback(request: Request, db: Database, state: str = "", code: str = "", error: str = ""):
    settings = get_settings()
    attempt = db.scalar(
        select(OAuthAttempt).where(OAuthAttempt.state_hash == digest(state)).with_for_update()
    )
    browser = request.cookies.get(settings.oauth_cookie, "")
    if (
        attempt is None
        or attempt.expires_at <= now()
        or not secrets.compare_digest(attempt.browser_hash, digest(browser))
    ):
        raise ApiError(400, "oauth_invalid", "Sign-in expired. Please start again.")
    verifier, nonce = decrypt(attempt.verifier), attempt.nonce
    db.delete(attempt)
    db.commit()  # Consume before exchange: callback replay cannot create another session.
    if error or not code:
        return RedirectResponse(settings.frontend_url + "?auth=cancelled", status_code=303)
    try:
        sub, profile, credentials = exchange_code(code, verifier, nonce)
    except ApiError:
        raise
    except Exception:
        # Never place Google's response, authorization code or token into logs/errors.
        raise ApiError(400, "oauth_failed", "Google sign-in failed. Please try again.") from None
    user = db.get(User, profile["permissionId"], with_for_update=True)
    if not credentials.refresh_token:
        raise ApiError(400, "offline_access_missing", "Google did not grant offline access.")
    if user is None:
        user = User(id=profile["permissionId"], google_sub=sub)
        db.add(user)
    if user.google_sub != sub:
        raise ApiError(409, "identity_conflict", "Google identity could not be matched.")
    user.display_name = profile.get("displayName", "")
    user.email = profile.get("emailAddress", "")
    user.credentials = encrypt(credentials.to_json(strip=["client_secret"]))
    user.reauth_required = False
    # Rotate this browser's previous session. Its push subscription is removed by FK cascade.
    old = request.cookies.get(settings.session_cookie)
    if old:
        db.execute(delete(LoginSession).where(LoginSession.token_hash == digest(old)))
    db.flush()  # Insert a new user before its session foreign key is written.
    raw_token = random_token()
    db.add(
        LoginSession(
            token_hash=digest(raw_token),
            user_id=user.id,
            expires_at=now() + timedelta(days=settings.session_days),
        )
    )
    db.commit()
    response = RedirectResponse(settings.frontend_url, status_code=303)
    response.delete_cookie(settings.oauth_cookie, path="/")
    set_session_cookie(response, raw_token)
    return response


@router.get("/me")
def me(principal: CurrentUser, db: Database):
    user = db.get(User, principal.user_id)
    return {
        "user": {"id": user.id, "displayName": user.display_name, "emailAddress": user.email},
        "googleReauthRequired": user.reauth_required,
    }


@router.post("/logout", status_code=204)
def logout(principal: CurrentUser, db: Database, response: Response):
    # Frontend must finish its final sync BEFORE this call. Other devices keep their sessions.
    db.execute(delete(LoginSession).where(LoginSession.token_hash == principal.session_hash))
    db.commit()
    response.delete_cookie(get_settings().session_cookie, path="/")
