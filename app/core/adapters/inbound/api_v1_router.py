"""API v1 라우터 집합기(aggregator).

목적: 각 도메인별 inbound HTTP 라우터를 "/api/v1" 하나의 버전 프리픽스 아래로
모아, FastAPI 애플리케이션이 include할 단일 라우터를 제공한다.
핵심책임: 라우팅 배선만 담당 — 인증·모바일·대시보드·디바이스 라우터를 순서대로 등록.
주요 협력자: auth_router / mobile_router / dashboard_router / device_router
(모두 같은 inbound 어댑터), fastapi.APIRouter.
"""

from fastapi import APIRouter

from app.core.adapters.inbound.auth_router import auth_router
from app.core.adapters.inbound.dashboard_router import dashboard_router
from app.core.adapters.inbound.device_router import device_router
from app.core.adapters.inbound.mobile_router import mobile_router

# "/api/v1": API 버전 경계. 하위 라우터를 이 프리픽스 아래로 묶어
# 향후 v2 도입 시 이 파일만 갈아끼우면 되도록 버전 축을 한 곳에 고정한다.
api_v1_router = APIRouter(prefix="/api/v1")

api_v1_router.include_router(auth_router)
api_v1_router.include_router(mobile_router)
api_v1_router.include_router(dashboard_router)
api_v1_router.include_router(device_router)
