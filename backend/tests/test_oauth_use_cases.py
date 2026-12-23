from uuid import uuid4

import pytest

from backend.application.oauth.oauth_login import (
    ExternalOAuthUser,
    OAuthAuthorizationCodeMissing,
    OAuthGroupRecord,
    OAuthLoginAttempt,
    OAuthNotConfigured,
    OAuthProviderReturnedError,
    OAuthStateInvalid,
    OAuthUserRecord,
    ProcessOAuthCallback,
    StartOAuthLogin,
    safe_redirect_path,
)


USER_ID = uuid4()
GROUP_ID = uuid4()
CALLBACK = {
    "code": "auth-code",
    "error": None,
    "state": "state",
    "login_token": "login-token",
}


class StubOAuthProvider:
    def __init__(self, *, configured: bool = True):
        self.configured = configured
        self.authorization_states = []
        self.fetched_codes = []
        self.external_user = ExternalOAuthUser(
            provider_user_id="google-user-1",
            email="traveler@example.com",
        )

    def is_configured(self):
        return self.configured

    def build_authorization_url(self, *, state: str):
        self.authorization_states.append(state)
        return f"https://accounts.google.com/auth?state={state}"

    async def fetch_user_info(self, *, code: str):
        self.fetched_codes.append(code)
        return self.external_user


class StubOAuthUserRepository:
    def __init__(self):
        self.users_by_provider_id = {}
        self.users_by_email = {}
        self.created_provider_users = []
        self.linked_provider_accounts = []

    def get_by_provider_user_id(self, provider_user_id: str):
        return self.users_by_provider_id.get(provider_user_id)

    def get_by_email(self, email: str):
        return self.users_by_email.get(email)

    def create_provider_user(self, *, email: str, provider_user_id: str):
        self.created_provider_users.append(
            {"email": email, "provider_user_id": provider_user_id}
        )
        return make_user(email=email, auth_provider="google")

    def link_provider_account(self, *, user_id, provider_user_id: str):
        self.linked_provider_accounts.append(
            {"user_id": user_id, "provider_user_id": provider_user_id}
        )
        return make_user(auth_provider="google")


class StubAccessTokenProvider:
    def __init__(self):
        self.subjects = []

    def create_access_token(self, *, subject: str):
        self.subjects.append(subject)
        return f"jwt:{subject}"


class StubLoginTokenSigner:
    def __init__(self, redirect_to: str = "/"):
        self.signed = []
        self.redirect_to = redirect_to

    def sign(self, attempt: OAuthLoginAttempt) -> str:
        self.signed.append(attempt)
        return "login-token"

    def read(self, login_token: str):
        if login_token != "login-token":
            return None
        return OAuthLoginAttempt(state="state", redirect_to=self.redirect_to)


def make_user(*, email: str = "traveler@example.com", auth_provider: str = "email"):
    return OAuthUserRecord(
        id=USER_ID,
        email=email,
        is_active=True,
        is_superuser=False,
        auth_provider=auth_provider,
        groups=(OAuthGroupRecord(id=GROUP_ID, name="Customers"),),
    )


def test_start_oauth_login_uses_a_new_random_state_each_time():
    provider = StubOAuthProvider()
    signer = StubLoginTokenSigner()
    use_case = StartOAuthLogin(oauth_provider=provider, login_token_signer=signer)

    result = use_case.execute(redirect="/booking/checkout")
    use_case.execute(redirect="/booking/checkout")

    first, second = provider.authorization_states
    assert first != second
    assert len(first) >= 32
    assert result.url == f"https://accounts.google.com/auth?state={first}"
    assert result.login_token == "login-token"
    assert signer.signed[0] == OAuthLoginAttempt(
        state=first, redirect_to="/booking/checkout"
    )


@pytest.mark.parametrize(
    ("redirect", "expected"),
    [
        ("/my?tab=paid#top", "/my?tab=paid#top"),
        (None, "/"),
        ("", "/"),
        ("https://evil.example", "/"),
        ("//evil.example", "/"),
        ("/\\evil.example", "/"),
        ("/\t/evil.example", "/"),
        ("/\n/evil.example", "/"),
        ("javascript:alert(1)", "/"),
    ],
)
def test_safe_redirect_path_stays_on_our_site(redirect, expected):
    assert safe_redirect_path(redirect) == expected


def test_start_oauth_login_rejects_missing_provider_config():
    use_case = StartOAuthLogin(
        oauth_provider=StubOAuthProvider(configured=False),
        login_token_signer=StubLoginTokenSigner(),
    )

    with pytest.raises(OAuthNotConfigured):
        use_case.execute(redirect="/")


@pytest.mark.asyncio
async def test_process_oauth_callback_links_existing_email_account():
    provider = StubOAuthProvider()
    repository = StubOAuthUserRepository()
    existing_user = make_user(auth_provider="email")
    repository.users_by_email["traveler@example.com"] = existing_user
    token_provider = StubAccessTokenProvider()
    use_case = ProcessOAuthCallback(
        oauth_provider=provider,
        user_repository=repository,
        access_token_provider=token_provider,
        login_token_signer=StubLoginTokenSigner(redirect_to="/dashboard"),
    )
    result = await use_case.execute(**CALLBACK)

    assert result.access_token == "jwt:traveler@example.com"
    assert result.redirect_to == "/dashboard"
    assert result.user.auth_provider == "google"
    assert repository.linked_provider_accounts == [
        {"user_id": USER_ID, "provider_user_id": "google-user-1"}
    ]
    assert repository.created_provider_users == []
    assert token_provider.subjects == ["traveler@example.com"]


@pytest.mark.asyncio
async def test_process_oauth_callback_uses_existing_provider_account():
    provider = StubOAuthProvider()
    repository = StubOAuthUserRepository()
    repository.users_by_provider_id["google-user-1"] = make_user(auth_provider="google")
    use_case = ProcessOAuthCallback(
        oauth_provider=provider,
        user_repository=repository,
        access_token_provider=StubAccessTokenProvider(),
        login_token_signer=StubLoginTokenSigner(),
    )

    result = await use_case.execute(**CALLBACK)

    assert result.user.auth_provider == "google"
    assert result.redirect_to == "/"
    assert repository.linked_provider_accounts == []
    assert repository.created_provider_users == []


@pytest.mark.asyncio
async def test_process_oauth_callback_creates_provider_user_when_missing():
    provider = StubOAuthProvider()
    repository = StubOAuthUserRepository()
    use_case = ProcessOAuthCallback(
        oauth_provider=provider,
        user_repository=repository,
        access_token_provider=StubAccessTokenProvider(),
        login_token_signer=StubLoginTokenSigner(),
    )

    result = await use_case.execute(**CALLBACK)

    assert result.user.email == "traveler@example.com"
    assert repository.created_provider_users == [
        {"email": "traveler@example.com", "provider_user_id": "google-user-1"}
    ]


@pytest.mark.asyncio
async def test_process_oauth_callback_rejects_provider_error_and_missing_code():
    use_case = ProcessOAuthCallback(
        oauth_provider=StubOAuthProvider(),
        user_repository=StubOAuthUserRepository(),
        access_token_provider=StubAccessTokenProvider(),
        login_token_signer=StubLoginTokenSigner(),
    )

    with pytest.raises(OAuthProviderReturnedError):
        await use_case.execute(**{**CALLBACK, "error": "access_denied"})

    with pytest.raises(OAuthAuthorizationCodeMissing):
        await use_case.execute(**{**CALLBACK, "code": None})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changed",
    [
        {"state": None},
        {"state": "another-state"},
        {"login_token": None},
        {"login_token": "tampered"},
    ],
)
async def test_process_oauth_callback_rejects_a_login_from_another_browser(changed):
    provider = StubOAuthProvider()
    repository = StubOAuthUserRepository()
    use_case = ProcessOAuthCallback(
        oauth_provider=provider,
        user_repository=repository,
        access_token_provider=StubAccessTokenProvider(),
        login_token_signer=StubLoginTokenSigner(),
    )

    with pytest.raises(OAuthStateInvalid):
        await use_case.execute(**{**CALLBACK, **changed})

    assert provider.fetched_codes == []
    assert repository.created_provider_users == []
