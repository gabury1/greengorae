# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Inbound(driving)   [폴더: adapters/inbound]
# 왜 이 레이어인가: HTTP 입력을 받는 하위 라우터(auth/mobile/dashboard/device)를
#   "/api/v1" 프리픽스 아래로 묶어 하나의 진입점으로 조립하는 배선 파일이다.
#   비즈니스 규칙·유스케이스 조율이 전혀 없고, 오직 외부(HTTP)→안쪽으로 들어오는
#   문(inbound driving adapter)들을 한데 모아 FastAPI 앱에 노출한다.
# 의존 규칙: 바깥→안 방향만. inbound 어댑터끼리(형제 라우터)의 조립은 허용,
#   application/domain을 직접 참조해도 되지만(어댑터→안쪽) 그 반대는 금지.
# 경계 점검: ✅ import는 fastapi(프레임워크)와 형제 inbound 라우터뿐 —
#   application/domain을 직접 건드리지 않고, domain/ports가 이 파일을 참조하지도 않는다.
#   inbound 어댑터가 프레임워크(fastapi)에 의존하는 것은 이 레이어의 정상 형태다.
# ═══════════════════════════════════════════════════════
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
