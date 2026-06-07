from fastapi import APIRouter, Depends

from app.common.dependencies import (
    get_current_session_usecase,
    get_join_store_usecase,
    get_logout_usecase,
    get_refresh_token_usecase,
    get_social_login_usecase,
)
from app.core.adapters.inbound.dto.auth_request import (
    JoinStoreRequest,
    LogoutRequest,
    RefreshTokenRequest,
    SocialLoginRequest,
)
from app.core.application import (
    GetCurrentSessionUsecase,
    JoinStoreUsecase,
    LogoutUsecase,
    RefreshTokenUsecase,
    SocialLoginUsecase,
)

auth_router = APIRouter(prefix="/auth", tags=["auth"])


@auth_router.post("/social-login")
def social_login(
    request: SocialLoginRequest,
    usecase: SocialLoginUsecase = Depends(get_social_login_usecase),
):
    return usecase.execute(request)


@auth_router.post("/join-store")
def join_store(
    request: JoinStoreRequest,
    usecase: JoinStoreUsecase = Depends(get_join_store_usecase),
):
    return usecase.execute(request)


@auth_router.post("/refresh")
def refresh_token(
    request: RefreshTokenRequest,
    usecase: RefreshTokenUsecase = Depends(get_refresh_token_usecase),
):
    return usecase.execute(request)


@auth_router.post("/logout")
def logout(
    request: LogoutRequest,
    usecase: LogoutUsecase = Depends(get_logout_usecase),
):
    return usecase.execute(request)


@auth_router.get("/me")
def get_me(
    usecase: GetCurrentSessionUsecase = Depends(get_current_session_usecase),
):
    return usecase.execute()
