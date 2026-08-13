"""소셜 인증(OAuth/OIDC) provider 검증 포트.

목적: 외부 소셜 자격증명을 검증해 신원(SocialAccount)으로 환원하는 계약을 정의한다.
핵심책임:
  - SocialCredential: 애플리케이션→verifier로 넘기는 입력 값객체(코드/access/id 토큰 등).
  - SocialAccount: 검증 성공 시 돌려받는 신원 값객체(subject, email, 검증여부).
  - SocialProviderVerifier: verify(credential)->account 계약(Protocol).
주요 협력자: app.core.domain.models.member.member.OauthProvider(provider 열거)를 재사용하고, 실제 구현은
  provider별 outbound 어댑터가 담당한다. 유스케이스는 이 Protocol에만 의존한다.
"""

from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

from app.core.domain.models.member.member import OauthProvider

# provider가 넘기는 자격증명의 형태 구분 — 검증 경로(코드 교환 vs 토큰 직접검증)가 갈린다.
OAuthCredentialType = Literal["authorization_code", "access_token", "id_token"]


@dataclass(frozen=True)
class SocialAccount:
    # 검증 결과 신원. frozen=불변 값객체(계약 경계에서 변조 방지).
    provider: OauthProvider
    oauth_subject: str  # provider 내 안정적 고유 식별자(email과 달리 바뀌지 않음) — 계정 매칭 키.
    email: str | None
    display_name: str | None
    email_verified: bool = False  # provider가 이메일 소유를 확인했는지. 기본 False로 미검증을 안전측으로.


@dataclass(frozen=True)
class SocialCredential:
    # verifier에 넘기는 입력. credential_type에 따라 credential 해석이 달라진다.
    provider: OauthProvider
    credential_type: OAuthCredentialType
    credential: str
    raw_nonce: str | None = None  # OIDC 재생공격 방지용 nonce 원문 — id_token 검증 시 대조.
    provider_client_id: str | None = None  # 멀티 클라이언트(iOS/Android/web) audience 검증용.


@runtime_checkable
class SocialProviderVerifier(Protocol):
    # 계약만 선언 — 서명검증/네트워크 등 구현은 outbound 어댑터로. 실패는 구현이 예외로 표현.
    def verify(self, credential: SocialCredential) -> SocialAccount:
        """Raises:
        AppException: credential.provider가 google/apple/kakao가 아니면
            AuthErrorCode.AUTH_PROVIDER_UNSUPPORTED. 그 provider에 필요한 서버
            설정(client_id·secret·private key 등)이 비어 있으면
            AuthErrorCode.AUTH_CONFIG_NOT_READY. credential의 형태가 provider
            기대(예: google=id_token, apple=authorization_code+nonce,
            kakao=access_token)와 다르거나, 실제 검증(서명·발급자·audience·토큰
            교환·프로바이더 응답 간 신원 일치 등)이 어느 단계에서든 실패하면 —
            원인을 밖으로 노출하지 않고 단일화해 —
            AuthErrorCode.PROVIDER_CREDENTIAL_INVALID.
        """
        ...
