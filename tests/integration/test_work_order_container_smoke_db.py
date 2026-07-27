"""O1-2 / 렌즈 I-4 — build_app_container work-order 배선 스모크.

`container.py`의 work-order 배선(`work_order_repo = PostgresWorkOrderRepository(...)`,
유스케이스 5개 조립)과 `dependencies.py`의 work-order provider를 실제로 태우는
테스트가 없었다: 라우터 단위테스트는 dependencies override로 배선을 우회하고,
통합테스트는 컨테이너 없이 어댑터를 직접 생성한다. 그래서 조립 지점(생성자 인자·
provider getter)이 틀려도 스위트가 안 빨개진다.

이 스모크는 **실제 build_app_container를 태워** 앱을 기동하고 work-order 엔드포인트
1개(GET /dashboard/work-orders)를 호출한다 — list 유스케이스 → work_order_repo →
DB까지 배선을 관통한다. 인증만 dependency override로 통과시키고(work-order 배선은
override하지 않는다 — 그게 검증 대상), 컨테이너의 work-order 조립은 실물 그대로 탄다.

로컬 Postgres(compose)가 없으면 skip (가드 계약은 tests/integration/conftest.py).
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.config import Settings
from app.common.container import build_app_container
from app.common.dependencies import get_dashboard_admin_session
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.ports.external.dashboard_auth import DashboardSession
from tests.integration.conftest import make_integration_engine


DB_URL = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"


def _build_smoke_client() -> TestClient:
    # 접속·work_orders 테이블 존재를 먼저 확인 — 없으면 여기서 skip/fail(conftest 가드).
    # build_app_container가 verify_ready()로 DB를 강제 검증하기 전에 태워 스킵 의미를 살린다.
    make_integration_engine(DB_URL, required_tables={"work_orders": "마이그레이션 미적용"})

    # invite_code_hash_secret: 컨테이너가 member 저장소를 조립하며 비어있으면 거부한다
    # (work-order와 무관한 형제 배선의 기동 전제일 뿐 — 스모크 값으로 채운다).
    settings = Settings(
        _env_file=None,
        database_url=DB_URL,
        invite_code_hash_secret="smoke-secret",
        jwt_secret_key="smoke-secret",
    )
    container = build_app_container(settings)

    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = container
    # 인증만 우회 — work-order 컨테이너 배선(repo·유스케이스)은 실물 그대로 탄다.
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        email="smoke@local",
        is_platform_admin=True,
    )
    return TestClient(app, raise_server_exceptions=False)


def test_work_order_list_endpoint_rides_real_container_wiring():
    """실 build_app_container → GET /dashboard/work-orders 200 + list envelope.

    통과 조건: 앱 기동(컨테이너 build 성공) + work-order 엔드포인트가 배선을 타고
    200을 돌려준다. 데이터가 비어도(빈 list) 배선이 관통했음을 증명한다 —
    provider getter가 usecase를, usecase가 work_order_repo를, repo가 DB를 실제로 탔다.
    """
    client = _build_smoke_client()

    response = client.get("/api/v1/dashboard/work-orders")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == 200
    assert isinstance(body["data"], list)
