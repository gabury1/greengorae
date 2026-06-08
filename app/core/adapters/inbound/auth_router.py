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
    return success(usecase.execute(request))


@auth_router.post(
    "/dev-token",
    response_model=DevAuthTokenEnvelope,
    dependencies=[Depends(get_required_api_key_verifier)],
)
def dev_auth_token(
    request: DevAuthTokenRequest,
    usecase: DevAuthTokenUsecase = Depends(get_dev_auth_token_usecase),
):
    """DEVELOPMENT TEST ONLY. Remove this endpoint before production deployment."""
    return success(usecase.execute(request))


@auth_router.post("/join-store", response_model=JoinStoreEnvelope)
def join_store(
    request: JoinStoreRequest,
    usecase: JoinStoreUsecase = Depends(get_join_store_usecase),
):
    return success(usecase.execute(request))


@auth_router.post("/refresh", response_model=RefreshTokenEnvelope)
def refresh_token(
    request: RefreshTokenRequest,
    usecase: RefreshTokenUsecase = Depends(get_refresh_token_usecase),
):
    return success(usecase.execute(request))


@auth_router.post("/logout", response_model=LogoutEnvelope)
def logout(
    request: LogoutRequest,
    usecase: LogoutUsecase = Depends(get_logout_usecase),
):
    return success(usecase.execute(request))


@auth_router.get("/me", response_model=AuthMeEnvelope)
def get_me(
    access_token: str = Depends(get_bearer_token),
    usecase: GetCurrentSessionUsecase = Depends(get_current_session_usecase),
):
    return success(usecase.execute(access_token))
