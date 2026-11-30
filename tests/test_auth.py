import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials
from oauthlib.oauth2 import WebApplicationClient

from app.auth.google import DRIVE_SCOPE, access_token, exchange_code
from app.core.errors import ApiError
from app.core.security import decrypt, encrypt, now
from app.db.models import User
from app.db.session import lock_user


@pytest.mark.parametrize("parsed_scope", [False, True])
def test_exchange_accepts_google_scopes_as_text_or_oauthlib_list(parsed_scope):
    # Google sends text; OAuthlib converts it to a list before our code sees it.
    # Keep the real parser in this regression test so a mocked flow cannot hide this.
    payload = {"access_token": "example-access", "token_type": "Bearer", "scope": DRIVE_SCOPE}
    token = (
        WebApplicationClient("test-client").parse_request_body_response(json.dumps(payload))
        if parsed_scope
        else payload
    )
    credentials = Credentials(token="example-access", id_token="example-id-token")
    with (
        patch("app.auth.google.make_flow") as make_flow,
        patch(
            "app.auth.google.id_token.verify_oauth2_token",
            return_value={"nonce": "expected-nonce", "sub": "openid-user"},
        ),
        patch("app.auth.google.httpx.Client") as http_client,
    ):
        http_client.return_value.__enter__.return_value.get.return_value = httpx.Response(
            200,
            json={"user": {"permissionId": "drive-user"}},
            request=httpx.Request("GET", "https://www.googleapis.com/drive/v3/about"),
        )
        make_flow.return_value.oauth2session = SimpleNamespace(token=token)
        make_flow.return_value.credentials = credentials
        user_id, profile, returned_credentials = exchange_code("code", "verifier", "expected-nonce")
    assert user_id == "openid-user"
    assert profile["permissionId"] == "drive-user"
    assert returned_credentials is credentials


def test_exchange_rejects_missing_drive_permission_before_using_drive():
    with (
        patch("app.auth.google.make_flow") as make_flow,
        patch(
            "app.auth.google.id_token.verify_oauth2_token",
            return_value={"nonce": "expected-nonce", "sub": "openid-user"},
        ),
        patch("app.auth.google.httpx.Client") as http_client,
        pytest.raises(ApiError) as caught,
    ):
        make_flow.return_value.oauth2session = SimpleNamespace(token={"scope": ["openid"]})
        make_flow.return_value.credentials = Credentials(token="example", id_token="example")
        exchange_code("code", "verifier", "expected-nonce")
    assert caught.value.code == "drive_permission_missing"
    http_client.assert_not_called()


def test_authentication_origin_cookie_and_identity(client):
    response = client.get("/api/v1/auth/me")
    assert response.json()["user"]["id"] == "drive-user"
    assert "HttpOnly" in response.headers["set-cookie"]
    assert "access_token" not in response.text
    assert (
        client.get("/api/v1/auth/me", headers={"Origin": "https://evil.example"}).status_code == 403
    )
    client.cookies.clear()
    assert client.get("/api/v1/auth/me").status_code == 401


def test_state_is_browser_bound_and_pkce_is_enabled(client):
    login = client.get("/api/v1/auth/login", follow_redirects=False)
    query = parse_qs(urlsplit(login.headers["location"]).query)
    assert query["access_type"] == ["offline"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["nonce"]
    client.cookies.clear()
    response = client.get(
        "/api/v1/auth/callback", params={"state": query["state"][0], "code": "fake"}
    )
    assert response.status_code == 400


def test_callback_cannot_be_replayed(client):
    login = client.get("/api/v1/auth/login", follow_redirects=False)
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    response = client.get(
        "/api/v1/auth/callback",
        params={"state": state, "error": "access_denied"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert (
        client.get("/api/v1/auth/callback", params={"state": state, "code": "fake"}).status_code
        == 400
    )


def credentials_json():
    return Credentials(
        token="expired",
        refresh_token="secret-refresh",
        token_uri="https://oauth2.googleapis.com/token",
        client_id="test-client",
        client_secret="test-secret",
        expiry=(now() - timedelta(hours=1)).replace(tzinfo=None),
    ).to_json()


def test_token_refresh_persists_encrypted_credentials(database):
    with database() as db:
        user = lock_user(db, "drive-user")
        user.credentials = encrypt(credentials_json())

        def refresh(credentials, request):
            credentials.token = "new-access"
            credentials.expiry = (now() + timedelta(hours=1)).replace(tzinfo=None)

        with patch.object(Credentials, "refresh", refresh):
            assert access_token(db, user) == "new-access"
        assert "secret-refresh" not in user.credentials
        assert json.loads(decrypt(user.credentials))["token"] == "new-access"


@pytest.mark.parametrize(
    "provider_error,status,flag",
    [("invalid_grant", 401, True), ("temporarily_unavailable", 503, False)],
)
def test_refresh_error_classification(database, provider_error, status, flag):
    with database() as db:
        user = lock_user(db, "drive-user")
        user.credentials = encrypt(credentials_json())
        db.commit()
        with (
            patch.object(
                Credentials,
                "refresh",
                side_effect=RefreshError("Provider failure", {"error": provider_error}),
            ),
            pytest.raises(ApiError) as caught,
        ):
            access_token(db, user)
        assert caught.value.status == status
    with database() as db:
        assert db.get(User, "drive-user").reauth_required is flag


def test_logout_invalidates_session(client):
    assert client.post("/api/v1/auth/logout").status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401


def test_successful_callback_creates_new_user_without_exposing_google_tokens(client, database):
    login = client.get("/api/v1/auth/login", follow_redirects=False)
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    credentials = Credentials(
        token="private-access",
        refresh_token="private-refresh",
        token_uri="https://oauth2.googleapis.com/token",
        client_id="test-client",
        client_secret="test-secret",
    )
    with patch(
        "app.auth.router.exchange_code",
        return_value=(
            "new-sub",
            {
                "permissionId": "new-drive-id",
                "displayName": "New user",
                "emailAddress": "new@example.com",
            },
            credentials,
        ),
    ):
        response = client.get(
            "/api/v1/auth/callback", params={"state": state, "code": "fake"}, follow_redirects=False
        )
    assert response.status_code == 303
    assert response.headers["location"] == "http://localhost:5173/textbook/"
    assert "private-access" not in str(response.headers)
    assert "private-refresh" not in response.text
    assert client.get("/api/v1/auth/me").json()["user"]["id"] == "new-drive-id"
    with database() as db:
        user = db.get(User, "new-drive-id")
        assert "private-refresh" not in user.credentials
        assert json.loads(decrypt(user.credentials))["refresh_token"] == "private-refresh"
