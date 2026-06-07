from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from app.core.ports.auth_repository import OAuthProvider


@dataclass(frozen=True)
class SocialAccount:
    provider: OAuthProvider
    oauth_subject: str
    email: str | None
    display_name: str | None


@runtime_checkable
class SocialProviderVerifier(Protocol):
    def verify(self, provider: OAuthProvider, provider_token: str) -> SocialAccount: ...
