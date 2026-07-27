"""인증/온보딩 HTTP 엔드포인트의 요청 바디 DTO 모음.

목적: 소셜 로그인·매장합류·토큰 갱신/로그아웃·개발용 토큰 발급 요청의 입력 형태를
      Pydantic 모델로 선언해 FastAPI 라우터 진입 시점에 검증·파싱한다.
핵심책임: 외부 JSON → 검증된 파이썬 값 번역(형식 계약). 도메인 규칙은 담지 않는다.
주요 협력자: FastAPI 라우터(이 DTO를 시그니처로 받아 유스케이스 호출로 넘김),
            OAuth 공급자(kakao/google/apple)별 크리덴셜 형식.
"""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.core.domain.models.member.member import OauthProvider


# 허용 공급자/크리덴셜 종류를 Literal로 고정 — 잘못된 문자열은 검증 단계에서 조기 차단.
# credential_type이 provider에 따라 의미가 달라(예: apple=id_token, kakao=access_token 등)
# 라우터/유스케이스가 분기 판단할 근거를 입력에서부터 명시한다.
# 값 목록은 도메인 enum 이 소유한다 — 손으로 베끼면 갈린다(실제로 naver 가 도메인·DB 에만 있고 여기엔 없었다).
OAuthProvider = OauthProvider
OAuthCredentialType = Literal["authorization_code", "access_token", "id_token"]


class SocialLoginRequest(BaseModel):
    provider: OAuthProvider
    credential_type: OAuthCredentialType
    credential: str = Field(min_length=1)  # 빈 크리덴셜은 무의미 → 최소길이로 방어
    raw_nonce: str | None = None  # Apple id_token 재생공격 방지 nonce 검증용(공급자별 선택)
    provider_client_id: str | None = None  # 다중 클라이언트(iOS/web 등) audience 구분용(선택)


class JoinStoreRequest(BaseModel):
    join_store_token: str
    invite_code: str


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str


class DevAuthTokenRequest(BaseModel):
    # 개발/테스트 전용 토큰 발급 입력. 둘 다 선택이라 미지정 시 서버가 기본 주체를 채워
    # 로컬에서 손쉽게 인증 토큰을 얻게 한다(프로덕션 비활성 전제).
    member_id: UUID | None = None
    store_id: UUID | None = None
