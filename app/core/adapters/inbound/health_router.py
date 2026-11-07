"""로드 밸런서 헬스 체크용 인바운드 HTTP 어댑터. 인증 없이 부른다."""

from fastapi import APIRouter, Depends

from app.common.dependencies import get_check_database_readiness_usecase
from app.common.response import success
from app.core.application.ops import CheckDatabaseReadinessUsecase

health_router = APIRouter(prefix="/health", tags=["health"])


@health_router.get("/ready")
def get_ready(
    usecase: CheckDatabaseReadinessUsecase = Depends(get_check_database_readiness_usecase),
):
    """DB 에 닿으면 200, 못 닿거나 시간 제한(`TEMPIO_READINESS_TIMEOUT_SECONDS`)을 넘기면 503.

    앱 프로세스가 살아 있는지만 보는 경로(`/openapi.json`)와 달리, 주 DB 가 죽으면 이 대를 빼게 한다.
    """
    return success(usecase.execute())
