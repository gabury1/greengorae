#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Inbound(driving)   [폴더: adapters/inbound]
# 왜 이 레이어인가: HTTP POST/GET 요청을 받아 Pydantic DTO로 파싱하고, FastAPI
#   Depends로 주입받은 Usecase를 호출한 뒤 응답을 success() 봉투로 감싸 돌려준다.
#   자기 비즈니스 규칙은 0 — 순수하게 "바깥(HTTP) → 안(application)"으로 번역하는
#   문(門)이므로 driving 어댑터다.
# 의존 규칙: 어댑터는 안쪽(application)만 호출 가능. application → domain은 참조하되
#   그 역방향(안이 바깥 어댑터를 앎)은 금지.
# 경계 점검: ✅ import는 fastapi(프레임워크) · app.common(크로스커팅) · inbound/dto ·
#   app.core.application(유스케이스 계약)뿐. 도메인 엔티티나 outbound 어댑터·인프라
#   구체클래스를 직접 건드리지 않고, 실제 usecase 인스턴스는 전부 get_*_usecase
#   의존성(=DI 배선)을 통해서만 받는다. 화살표가 안쪽으로만 향함.
#═══════════════════════════════════════════════════════
"""인증/세션 HTTP 진입점 (/auth/*).

목적: 소셜 로그인·매장 조인·토큰 리프레시·로그아웃·현재 세션 조회 등 인증 관련
      HTTP 요청을 받아 대응하는 Usecase 호출로 번역한다.
핵심책임: 요청 DTO 검증(Pydantic), Usecase 실행, success() 응답 봉투 래핑.
          라우팅과 번역만 담당하고 인증 로직 자체는 application/domain에 위임.
주요 협력자:
  - application: SocialLogin/DevAuthToken/JoinStore/RefreshToken/Logout/GetCurrentSession Usecase
  - common: success(응답 표준화), get_*_usecase·get_bearer_token·API키 검증기(DI/인증 배선)
  - inbound/dto: 요청·응답 스키마(Request/Envelope)
"""
from fastapi import APIRouter, Depends

from app.common.response import success
from app.common.dependencies import (
    get_bearer_token,
    get_current_session_usecase,
    get_dev_auth_token_usecase,
    get_join_store_usecase,
    get_logout_usecase,
    get_refresh_token_usecase,
    get_required_api_key_verifier,
    get_social_login_usecase,
)
from app.core.adapters.inbound.dto.auth_request import (
    DevAuthTokenRequest,
    JoinStoreRequest,
    LogoutRequest,
    RefreshTokenRequest,
    SocialLoginRequest,
)
from app.core.adapters.inbound.dto.auth_response import (
    AuthMeEnvelope,
    DevAuthTokenEnvelope,
    JoinStoreEnvelope,
    LogoutEnvelope,
    RefreshTokenEnvelope,
    SocialLoginEnvelope,
)
from app.core.application import (
    DevAuthTokenUsecase,
    GetCurrentSessionUsecase,
    JoinStoreUsecase,
    LogoutUsecase,
    RefreshTokenUsecase,
    SocialLoginUsecase,
)

auth_router = APIRouter(prefix="/auth", tags=["auth"])


@auth_router.post("/social-login", response_model=SocialLoginEnvelope)
def social_login(
    request: SocialLoginRequest,
    usecase: SocialLoginUsecase = Depends(get_social_login_usecase),
):
    return success(
        usecase.execute(
            provider=request.provider,
            credential_type=request.credential_type,
            credential=request.credential,
            raw_nonce=request.raw_nonce,
            provider_client_id=request.provider_client_id,
        )
    )


@auth_router.post(
    "/dev-token",
    response_model=DevAuthTokenEnvelope,
    # WHY: API 키 검증을 라우터 레벨 dependencies로 강제 — 개발 전용 토큰 발급이
    #      키 없이 노출되지 않도록. 아래 docstring대로 프로덕션 배포 전 제거 대상.
    dependencies=[Depends(get_required_api_key_verifier)],
)
def dev_auth_token(
    request: DevAuthTokenRequest,
    usecase: DevAuthTokenUsecase = Depends(get_dev_auth_token_usecase),
):
    """DEVELOPMENT TEST ONLY. Remove this endpoint before production deployment."""
    # req: HTTP DTO 를 원시값으로 풀어 넘긴다(usecase 는 HTTP 를 모른다).
    return success(
        usecase.execute(
            member_id=request.member_id,
            store_id=request.store_id,
        )
    )


@auth_router.post("/join-store", response_model=JoinStoreEnvelope)
def join_store(
    request: JoinStoreRequest,
    usecase: JoinStoreUsecase = Depends(get_join_store_usecase),
):
    return success(
        usecase.execute(
            join_store_token=request.join_store_token,
            invite_code=request.invite_code,
        )
    )


@auth_router.post("/refresh", response_model=RefreshTokenEnvelope)
def refresh_token(
    request: RefreshTokenRequest,
    usecase: RefreshTokenUsecase = Depends(get_refresh_token_usecase),
):
    return success(usecase.execute(refresh_token=request.refresh_token))


@auth_router.post("/logout", response_model=LogoutEnvelope)
def logout(
    request: LogoutRequest,
    usecase: LogoutUsecase = Depends(get_logout_usecase),
):
    return success(usecase.execute(refresh_token=request.refresh_token))


@auth_router.get("/me", response_model=AuthMeEnvelope)
def get_me(
    # WHY: 다른 엔드포인트와 달리 body DTO가 아니라 Authorization 헤더의 bearer
    #      토큰을 입력으로 받는다. 세션 조회는 이미 발급된 access_token 기준이라서.
    access_token: str = Depends(get_bearer_token),
    usecase: GetCurrentSessionUsecase = Depends(get_current_session_usecase),
):
    # CurrentSession(도메인 값객체) 자체가 아니라 그 표현용 auth/me 페이로드를 응답으로.
    return success(usecase.execute(access_token).auth_me_data)
