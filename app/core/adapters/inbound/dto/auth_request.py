# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Inbound(driving)   [폴더: adapters/inbound/dto]
# 왜 이 레이어인가: HTTP 요청 본문(JSON)을 Pydantic로 검증·역직렬화하는 입력 계약(DTO)만 정의한다.
#   외부(HTTP 클라이언트)에서 들어오는 원시 페이로드를 애플리케이션이 다룰 타입으로 번역하는
#   '바깥→안' 경계의 문 역할이며, 비즈니스 규칙이나 유스케이스 조율은 갖지 않는다.
# 의존 규칙: adapters→application→domain 방향만 허용. 여기선 프레임워크(pydantic)·표준타입에만 의존하고
#   domain/application을 참조해도 무방(안쪽을 향하므로). 단 domain 개념을 오염시키지 않도록 DTO에 격리한다.
# 경계 점검: ✅ import는 typing/uuid/pydantic뿐 — 도메인·인프라·유스케이스 어느 쪽도 끌어오지 않는 순수 입력 스키마다.
#   화살표 역행(안쪽이 이 DTO를 import) 없음. 프레임워크 결합은 inbound 어댑터에 국한되어 규칙 준수.
# ═══════════════════════════════════════════════════════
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


# 허용 공급자/크리덴셜 종류를 Literal로 고정 — 잘못된 문자열은 검증 단계에서 조기 차단.
# credential_type이 provider에 따라 의미가 달라(예: apple=id_token, kakao=access_token 등)
# 라우터/유스케이스가 분기 판단할 근거를 입력에서부터 명시한다.
OAuthProvider = Literal["kakao", "google", "apple"]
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
