# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Ports · 계약   [폴더: ports]
# 왜 이 레이어인가: 소셜 로그인 검증에 필요한 인터페이스(SocialProviderVerifier
#   Protocol)와 그 계약이 오가는 값객체(SocialCredential 입력 / SocialAccount 출력)를
#   '정의'만 한다. verify의 실제 구현(구글·카카오 등 토큰 서명검증, HTTP 호출)은 여기 없고
#   outbound 어댑터가 채운다. 도메인/유스케이스가 구체 provider SDK를 모른 채 이 축에
#   의존하게 만드는 의존성 역전의 경계.
# 의존 규칙: ports는 순수 계약 — 표준 라이브러리와 같은 레이어(ports)/domain만 참조,
#   adapters·fastapi·httpx·provider SDK 직접 import 금지.
# 경계 점검: ✅ import는 stdlib(dataclasses, typing)와 동일 ports 레이어의
#   auth_repository.OAuthProvider 뿐. 인프라·프레임워크 유입 없음. Protocol로 계약만 선언하고
#   구현 클래스는 존재하지 않아 포트로서 정상.
# ═══════════════════════════════════════════════════════
"""소셜 인증(OAuth/OIDC) provider 검증 포트.

목적: 외부 소셜 자격증명을 검증해 신원(SocialAccount)으로 환원하는 계약을 정의한다.
핵심책임:
  - SocialCredential: 애플리케이션→verifier로 넘기는 입력 값객체(코드/access/id 토큰 등).
  - SocialAccount: 검증 성공 시 돌려받는 신원 값객체(subject, email, 검증여부).
  - SocialProviderVerifier: verify(credential)->account 계약(Protocol).
주요 협력자: ports.auth_repository.OAuthProvider(provider 열거)를 재사용하고, 실제 구현은
  provider별 outbound 어댑터가 담당한다. 유스케이스는 이 Protocol에만 의존한다.
"""

from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

from app.core.ports.auth_repository import OAuthProvider

# provider가 넘기는 자격증명의 형태 구분 — 검증 경로(코드 교환 vs 토큰 직접검증)가 갈린다.
OAuthCredentialType = Literal["authorization_code", "access_token", "id_token"]


@dataclass(frozen=True)
class SocialAccount:
    # 검증 결과 신원. frozen=불변 값객체(계약 경계에서 변조 방지).
    provider: OAuthProvider
    oauth_subject: str  # provider 내 안정적 고유 식별자(email과 달리 바뀌지 않음) — 계정 매칭 키.
    email: str | None
    display_name: str | None
    email_verified: bool = False  # provider가 이메일 소유를 확인했는지. 기본 False로 미검증을 안전측으로.


@dataclass(frozen=True)
class SocialCredential:
    # verifier에 넘기는 입력. credential_type에 따라 credential 해석이 달라진다.
    provider: OAuthProvider
    credential_type: OAuthCredentialType
    credential: str
    raw_nonce: str | None = None  # OIDC 재생공격 방지용 nonce 원문 — id_token 검증 시 대조.
    provider_client_id: str | None = None  # 멀티 클라이언트(iOS/Android/web) audience 검증용.


@runtime_checkable
class SocialProviderVerifier(Protocol):
    # 계약만 선언 — 서명검증/네트워크 등 구현은 outbound 어댑터로. 실패는 구현이 예외로 표현.
    def verify(self, credential: SocialCredential) -> SocialAccount: ...
