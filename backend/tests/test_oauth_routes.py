from datetime import timedelta
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import httpx
import pytest

from backend.application.oauth.oauth_login import (
    ExternalOAuthUser,
    OAuthAuthorizationCodeMissing,
    OAuthAuthorizationUrl,
    OAuthCallbackResult,
    OAuthGroupRecord,
    OAuthLoginAttempt,
    OAuthUserRecord,
)
from backend.crud.users import create_user, get_user_by_email
from backend.infrastructure.oauth.google_oauth_provider import GoogleOAuthProvider
from backend.infrastructure.oauth.jwt_login_token_signer import JwtLoginTokenSigner
from backend.routers.oauth import (
    get_process_google_callback_use_case,
    get_start_google_login_use_case,
)
from tests.conftest import API_V1_PREFIX


USER_ID = uuid4()
GROUP_ID = uuid4()


class StubStartGoogleLoginUseCase:
    def __init__(self):
        self.calls = []

    def execute(self, *, redirect):
        self.calls.append(redirect)
        return OAuthAuthorizationUrl(
            url="https://accounts.google.com/auth", login_token="login-token"
        )


class StubProcessGoogleCallbackUseCase:
    def __init__(self, *, should_raise_missing_code: bool = False):
        self.calls = []
        self.should_raise_missing_code = should_raise_missing_code

    async def execute(self, *, code, error, state, login_token):
        self.calls.append(
            {
                "code": code,
                "error": error,
                "state": state,
                "login_token": login_token,
            }
        )
        if self.should_raise_missing_code:
            raise OAuthAuthorizationCodeMissing

        return OAuthCallbackResult(
            access_token="jwt-token",
            user=OAuthUserRecord(
                id=USER_ID,
                email="traveler@example.com",
                is_active=True,
                is_superuser=False,
                auth_provider="google",
                groups=(OAuthGroupRecord(id=GROUP_ID, name="Customers"),),
            ),
            redirect_to="/dashboard",
        )


def test_google_login_route_uses_start_login_use_case(client):
    use_case = StubStartGoogleLoginUseCase()
    client.app.dependency_overrides[get_start_google_login_use_case] = lambda: use_case

    try:
        response = client.get(
            f"{API_V1_PREFIX}/auth/google",
            params={"redirect": "/dashboard"},
            follow_redirects=False,
        )
    finally:
        client.app.dependency_overrides.clear()

    assert response.status_code in (302, 307)
    assert response.headers["location"] == "https://accounts.google.com/auth"
    assert use_case.calls == ["/dashboard"]


def test_google_callback_route_sets_cookie_and_redirects_to_frontend(
    client,
    monkeypatch,
):
    monkeypatch.setenv("FRONTEND_URL", "https://frontend.example.com")
    use_case = StubProcessGoogleCallbackUseCase()
    client.app.dependency_overrides[get_process_google_callback_use_case] = (
        lambda: use_case
    )

    try:
        response = client.get(
            f"{API_V1_PREFIX}/auth/google/callback",
            params={"code": "auth-code", "state": "state-value"},
            headers={"Cookie": "oauth_login=login-token"},
            follow_redirects=False,
        )
    finally:
        client.app.dependency_overrides.clear()

    assert response.status_code in (302, 307)
    assert response.headers["location"].startswith(
        "https://frontend.example.com/auth/google/callback?user="
    )
    assert "redirect=/dashboard" in response.headers["location"]
    assert "access_token=jwt-token" in response.headers["set-cookie"]
    assert use_case.calls == [
        {
            "code": "auth-code",
            "error": None,
            "state": "state-value",
            "login_token": "login-token",
        }
    ]


def test_google_callback_route_redirects_known_errors_to_login(
    client,
    monkeypatch,
):
    monkeypatch.setenv("FRONTEND_URL", "https://frontend.example.com")
    use_case = StubProcessGoogleCallbackUseCase(should_raise_missing_code=True)
    client.app.dependency_overrides[get_process_google_callback_use_case] = (
        lambda: use_case
    )

    try:
        response = client.get(
            f"{API_V1_PREFIX}/auth/google/callback",
            follow_redirects=False,
        )
    finally:
        client.app.dependency_overrides.clear()

    assert response.status_code in (302, 307)
    assert response.headers["location"] == (
        "https://frontend.example.com/auth/login?error=no_code"
    )


@pytest.fixture
def google(monkeypatch):
    """Real login routes, with only the call to Google replaced."""
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client-id")
    monkeypatch.setenv("FRONTEND_URL", "https://frontend.example.com")

    async def fetch_user_info(self, *, code: str):
        return ExternalOAuthUser(provider_user_id="g-1", email="traveler@example.com")

    monkeypatch.setattr(GoogleOAuthProvider, "fetch_user_info", fetch_user_info)


def start_login(client, redirect: str = "/my") -> str:
    response = client.get(
        f"{API_V1_PREFIX}/auth/google",
        params={"redirect": redirect},
        follow_redirects=False,
    )
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    return parse_qs(urlparse(response.headers["location"]).query)["state"][0]


def finish_login(client, state: str):
    return client.get(
        f"{API_V1_PREFIX}/auth/google/callback",
        params={"code": "auth-code", "state": state},
        follow_redirects=False,
    )


def is_signed_in(response) -> bool:
    return "access_token=" in response.headers.get("set-cookie", "")


def test_google_login_works_once_in_the_browser_that_started_it(client, google):
    state = start_login(client)

    first = finish_login(client, state)
    replay = finish_login(client, state)

    assert is_signed_in(first)
    assert first.headers["location"].endswith("&redirect=/my")
    assert not is_signed_in(replay)
    assert replay.headers["location"].endswith("/auth/login?error=invalid_state")


def test_google_login_link_from_an_attacker_does_not_sign_the_victim_in(client, google):
    attacker_state = start_login(client)
    client.cookies.clear()  # The victim's browser never started this login.

    assert not is_signed_in(finish_login(client, attacker_state))


def test_google_login_does_not_return_to_another_site(client, google):
    response = finish_login(client, start_login(client, "https://evil.example"))

    assert is_signed_in(response)
    assert response.headers["location"].endswith("&redirect=/")


def test_login_token_expires_and_cannot_be_changed(monkeypatch):
    signer = JwtLoginTokenSigner()
    attempt = OAuthLoginAttempt(state="state", redirect_to="/my")
    token = signer.sign(attempt)

    assert signer.read(token) == attempt
    assert signer.read(token[:-3] + "abc") is None
    monkeypatch.setattr(
        "backend.infrastructure.oauth.jwt_login_token_signer.LOGIN_TOKEN_LIFETIME",
        timedelta(seconds=-1),
    )
    assert signer.read(signer.sign(attempt)) is None


@pytest.mark.parametrize(
    ("verified", "signed_in"),
    [
        ({"verified_email": True}, True),
        ({"verified_email": False}, False),
        ({"verified_email": "true"}, False),
        ({}, False),
    ],
)
def test_google_login_links_an_account_only_with_a_verified_email(
    client, session, monkeypatch, verified, signed_in
):
    """Only Google's HTTP responses are replaced, so the real provider runs."""
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client-id")
    create_user(session, "owner@example.com", "pass")

    def google_response(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "google-token"})
        return httpx.Response(
            200, json={"id": "g-1", "email": "owner@example.com", **verified}
        )

    async_client = httpx.AsyncClient
    monkeypatch.setattr(
        "backend.infrastructure.oauth.google_oauth_provider.httpx.AsyncClient",
        lambda: async_client(transport=httpx.MockTransport(google_response)),
    )

    response = finish_login(client, start_login(client))

    assert is_signed_in(response) is signed_in
    linked = get_user_by_email(session, "owner@example.com").google_id
    assert linked == ("g-1" if signed_in else None)
    if not signed_in:
        assert response.headers["location"].endswith("error=email_not_verified")
