from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

from app.core.ports.auth_repository import OAuthProvider

OAuthCredentialType = Literal["authorization_code", "access_token", "id_token"]


@dataclass(frozen=True)
class SocialAccount:
    provider: OAuthProvider
    oauth_subject: str
    email: str | None
    display_name: str | None
    email_verified: bool = False


@dataclass(frozen=True)
class SocialCredential:
    provider: OAuthProvider
    credential_type: OAuthCredentialType
    credential: str
    raw_nonce: str | None = None
    provider_client_id: str | None = None


@runtime_checkable
class SocialProviderVerifier(Protocol):
    def verify(self, credential: SocialCredential) -> SocialAccount: ...
