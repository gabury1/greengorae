# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Inbound(driving)   [폴더: adapters/inbound/dto]
# 왜 이 레이어인가: 인증 유스케이스 결과를 HTTP 응답 바디(JSON) 스키마로 '번역'하는
#   출력 DTO 모음이다. 도메인/유스케이스가 돌려준 값을 바깥(클라이언트)이 이해하는
#   와이어 포맷(SuccessEnvelope, 토큰/멤버십 필드)으로 직렬화·계약화하는 것이 유일한 책임이며,
#   이는 안→바깥으로 나가는 driving 어댑터의 표현(presentation) 관심사다.
# 의존 규칙: inbound 어댑터는 안쪽(application·domain)을 참조해도 되나, DTO는 표현 전용이라
#   Pydantic/typing 같은 직렬화 프레임워크에만 의존하고 도메인 엔티티를 직접 노출하지 않는 게 이상적.
# 경계 점검: ✅ import는 typing·pydantic뿐 — 도메인/애플리케이션/아웃바운드 인프라를 전혀 끌어오지 않는다.
#   순수 표현 스키마라 바깥으로 향하는 경계를 넘지 않으며, 안쪽 레이어가 이 파일을 import하지도 않는다.
# ═══════════════════════════════════════════════════════
"""인증(소셜 로그인·매장 가입·토큰 갱신·로그아웃·auth/me) HTTP 응답 DTO.

목적: 인증 관련 유스케이스의 반환값을 클라이언트로 내보낼 JSON 응답 스키마로 고정한다.
핵심책임:
  - 공통 성공 래퍼(SuccessEnvelope[T])로 status/data/message 계약을 통일.
  - 각 엔드포인트별 응답 바디(SocialLogin/JoinStore/DevAuthToken/RefreshToken/Logout/AuthMe)와
    그 Envelope 별칭을 정의.
주요 협력자: pydantic(직렬화·검증), typing(Generic/Literal/Optional). 도메인·포트 직접 의존 없음 —
값은 상위 inbound 컨트롤러가 유스케이스 결과에서 채워 넣는다.
"""

from typing import Generic, Literal, Optional, TypeVar

from pydantic import BaseModel


# Literal 유니온으로 허용 값을 스키마 레벨에서 고정 — 잘못된 role/provider/status는 직렬화 계약에서 배제.
StoreRole = Literal["owner", "manager", "staff", "viewer"]
MembershipStatus = Literal["active", "none"]
OAuthProvider = Literal["kakao", "google", "apple"]
T = TypeVar("T")


class SuccessEnvelope(BaseModel, Generic[T]):
    # 모든 성공 응답의 공통 봉투. status=200 고정, message=None으로 성공 시 메시지 없음을 계약화.
    status: Literal[200] = 200
    data: T
    message: None = None


class SocialLoginResponse(BaseModel):
    # 소셜 로그인 직후 상태 — 매장 미가입 케이스를 포함하므로 store/token 계열은 모두 Optional.
    member_id: str
    store_id: Optional[str] = None
    store_role: Optional[StoreRole] = None
    membership_status: MembershipStatus
    # 매장 초대 수락이 필요한 신규 가입 플로우 여부. True면 join_store_token으로 후속 가입 진행.
    requires_store_invite: bool
    join_store_token: Optional[str] = None
    # 매장 가입 전이면 접근 토큰이 아직 없을 수 있어 Optional.
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None


class JoinStoreResponse(BaseModel):
    # 매장 가입 완료 응답 — 이 시점엔 매장/역할/토큰이 모두 확정이라 전 필드 필수.
    member_id: str
    store_id: str
    store_role: StoreRole
    membership_status: Literal["active"]
    access_token: str
    refresh_token: str


class DevAuthTokenResponse(BaseModel):
    # 개발용 직접 토큰 발급 응답. 실제 가입과 동일한 확정 상태 스키마를 재현.
    member_id: str
    store_id: str
    store_role: StoreRole
    membership_status: Literal["active"]
    access_token: str
    refresh_token: str


class RefreshTokenResponse(BaseModel):
    access_token: str
    refresh_token: str


class LogoutResponse(BaseModel):
    logged_out: bool


class AuthMeMemberResponse(BaseModel):
    id: str
    email: str
    display_name: str
    provider: OAuthProvider


class AuthMeStoreResponse(BaseModel):
    id: str
    name: str
    address: str


class AuthMeMembershipResponse(BaseModel):
    role: StoreRole
    status: Literal["active"]


class AuthMeResponse(BaseModel):
    # 현재 세션 요약 — 회원·매장·멤버십 세 조각을 합성한 중첩 응답.
    member: AuthMeMemberResponse
    store: AuthMeStoreResponse
    membership: AuthMeMembershipResponse


# 아래 Envelope 별칭들: 각 응답 타입을 공통 SuccessEnvelope로 감싼 구체 타입.
# FastAPI response_model에 그대로 물려 200 봉투 스키마를 엔드포인트별로 고정하기 위한 얇은 서브클래스.
class SocialLoginEnvelope(SuccessEnvelope[SocialLoginResponse]):
    pass


class JoinStoreEnvelope(SuccessEnvelope[JoinStoreResponse]):
    pass


class DevAuthTokenEnvelope(SuccessEnvelope[DevAuthTokenResponse]):
    pass


class RefreshTokenEnvelope(SuccessEnvelope[RefreshTokenResponse]):
    pass


class LogoutEnvelope(SuccessEnvelope[LogoutResponse]):
    pass


class AuthMeEnvelope(SuccessEnvelope[AuthMeResponse]):
    pass
