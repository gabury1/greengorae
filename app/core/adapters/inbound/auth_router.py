"""인증/세션 HTTP 인바운드 어댑터 (/auth/*).

목적: 소셜 로그인·개발용 토큰 발급·매장 조인·토큰 리프레시·로그아웃·세션 조회를
HTTP 요청으로 받아 해당 유스케이스 호출로 번역한다.
핵심 책임: 라우팅·요청 파싱만 담당한다. 유스케이스가 낸 SessionIssuedResult·
StoreJoinRequiredResult 같은 타입 결과를 응답 페이로드 모양으로 선언해 통과시키며,
업무 판정은 하나도 지지 않는다.
주요 협력자: app.core.application 의 인증 유스케이스, inbound DTO
(dto.auth_request/dto.auth_response), app.common.dependencies 의 DI 팩토리.
"""

from fastapi import APIRouter, Depends

from app.common.response import success
from app.common.dependencies import (
    get_bearer_token,
    resolve_mobile_session_usecase,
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
from app.core.application.auth.result.session_result import (
    SessionIssuedResult,
    StoreJoinRequiredResult,
    TokenIssueResult,
)
from app.core.adapters.inbound.dto.auth_response import (
    AuthMeEnvelope,
    DevAuthTokenEnvelope,
    JoinStoreEnvelope,
    LogoutEnvelope,
    RefreshTokenEnvelope,
    SocialLoginEnvelope,
    SocialLoginResponse,
)
from app.core.application import (
    DevAuthTokenUsecase,
    ResolveMobileSessionUsecase,
    JoinStoreUsecase,
    LogoutUsecase,
    RefreshTokenUsecase,
    SocialLoginUsecase,
)

auth_router = APIRouter(prefix="/auth", tags=["auth"])


# 유스케이스는 이제 타입으로 결과를 돌려준다(SessionIssuedResult / StoreJoinRequiredResult).
# 응답 JSON 모양은 그대로 유지하되, 그 변환을 여기서 한다 — 안쪽은 "없는 매장"의 값을
# 지어내지 않고, 바깥 계약이 요구하는 None 채움은 경계에서 처리한다.
def _social_login_payload(result: TokenIssueResult) -> SocialLoginResponse:
    if isinstance(result, StoreJoinRequiredResult):
        return SocialLoginResponse(
            member_id=str(result.member_id),
            store_id=None,
            store_role=None,
            membership_status="none",
            requires_store_invite=True,
            join_store_token=result.join_store_token,
            access_token=None,
            refresh_token=None,
        )
    return SocialLoginResponse(
        member_id=str(result.member_id),
        store_id=str(result.store_id),
        store_role=result.store_role,
        membership_status=result.membership_status,
        requires_store_invite=False,
        join_store_token=None,
        access_token=result.access_token,
        refresh_token=result.refresh_token,
    )


def _session_payload(result: SessionIssuedResult) -> dict:
    return {
        "member_id": str(result.member_id),
        "store_id": str(result.store_id),
        "store_role": result.store_role,
        "membership_status": result.membership_status,
        "access_token": result.access_token,
        "refresh_token": result.refresh_token,
    }


@auth_router.post("/social-login", response_model=SocialLoginEnvelope)
def social_login(
    request: SocialLoginRequest,
    usecase: SocialLoginUsecase = Depends(get_social_login_usecase),
):
    return success(
        _social_login_payload(
            usecase.execute(
                provider=request.provider,
                credential_type=request.credential_type,
                credential=request.credential,
                raw_nonce=request.raw_nonce,
                provider_client_id=request.provider_client_id,
            )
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
        _session_payload(
            usecase.execute(
                member_id=request.member_id,
                store_id=request.store_id,
            )
        )
    )


@auth_router.post("/join-store", response_model=JoinStoreEnvelope)
def join_store(
    request: JoinStoreRequest,
    usecase: JoinStoreUsecase = Depends(get_join_store_usecase),
):
    return success(
        _session_payload(
            usecase.execute(
                join_store_token=request.join_store_token,
                invite_code=request.invite_code,
            )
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
    usecase: ResolveMobileSessionUsecase = Depends(resolve_mobile_session_usecase),
):
    # MobileSession(도메인 값객체) 자체가 아니라 그 표현용 auth/me 페이로드를 응답으로.
    return success(usecase.execute(access_token=access_token).auth_me_data)
