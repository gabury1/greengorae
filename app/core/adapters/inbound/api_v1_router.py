"""API v1 라우터 집합기(aggregator)."""

from fastapi import APIRouter

from app.core.adapters.inbound.auth_router import auth_router
from app.core.adapters.inbound.dashboard_router import dashboard_router
from app.core.adapters.inbound.device_router import device_router
from app.core.adapters.inbound.health_router import health_router
from app.core.adapters.inbound.mobile_router import mobile_router

# "/api/v1": API 버전 경계. 하위 라우터를 이 프리픽스 아래로 묶어
# 향후 v2 도입 시 이 파일만 갈아끼우면 되도록 버전 축을 한 곳에 고정한다.
api_v1_router = APIRouter(prefix="/api/v1")

api_v1_router.include_router(auth_router)
api_v1_router.include_router(mobile_router)
api_v1_router.include_router(dashboard_router)
api_v1_router.include_router(device_router)
api_v1_router.include_router(health_router)
