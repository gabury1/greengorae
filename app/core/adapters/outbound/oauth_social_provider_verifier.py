from app.common.error import AppException, AuthErrorCode
from app.core.ports.auth_repository import OAuthProvider
from app.core.ports.social_auth import SocialAccount


class OAuthSocialProviderVerifier:
    def verify(self, provider: OAuthProvider, provider_token: str) -> SocialAccount:
        raise AppException(AuthErrorCode.AUTH_NOT_IMPLEMENTED)
