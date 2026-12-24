from datetime import timedelta

import jwt
from jwt.exceptions import InvalidTokenError

from backend.application.oauth.oauth_login import OAuthLoginAttempt
from backend.utils import security

LOGIN_TOKEN_LIFETIME = timedelta(minutes=10)


class JwtLoginTokenSigner:
    def sign(self, attempt: OAuthLoginAttempt) -> str:
        return security.create_access_token(
            {"oauth_state": attempt.state, "redirect_to": attempt.redirect_to},
            expires_delta=LOGIN_TOKEN_LIFETIME,
        )

    def read(self, login_token: str) -> OAuthLoginAttempt | None:
        try:
            payload = jwt.decode(
                login_token, security.SECRET_KEY, algorithms=[security.ALGORITHM]
            )
            return OAuthLoginAttempt(
                state=payload["oauth_state"], redirect_to=payload["redirect_to"]
            )
        except (InvalidTokenError, KeyError):
            return None
