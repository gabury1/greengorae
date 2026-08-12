"""대시보드 인증의 Security() 전환 검증.

Depends → Security + HTTPBearer 스키마로 전환하면 OpenAPI 문서에 보안 요구가
선언되어 Swagger UI에 자물쇠/Authorize 버튼이 생긴다. 런타임 동작(Bearer 검증,
dev 모드, 401 envelope)은 변하지 않아야 한다.
"""

from types import SimpleNamespace

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_dashboard_admin_session
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.auth import ResolveDashboardSessionUsecase
from app.core.ports.external.dashboard_auth import DashboardSession


def build_client() -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    # 헤더 추출 → 401 경로 검증에 필요한 최소 컨테이너
    app.state.container = SimpleNamespace(
        resolve_dashboard_session_usecase=ResolveDashboardSessionUsecase(
            token_verifier=None, admin_repository=None
        )
    )
    return TestClient(app, raise_server_exceptions=False)


def test_openapi_declares_bearer_security_scheme():
    client = build_client()

    schema = client.get("/openapi.json").json()

    schemes = schema.get("components", {}).get("securitySchemes", {})
    assert any(s.get("scheme") == "bearer" for s in schemes.values()), (
        f"HTTPBearer 스키마가 OpenAPI에 없음: {schemes}"
    )


def test_dashboard_routes_declare_security_requirement():
    client = build_client()

    schema = client.get("/openapi.json").json()

    path = schema["paths"]["/api/v1/dashboard/stores"]["get"]
    assert path.get("security"), "대시보드 라우트에 security 요구 선언이 없음 (Swagger 자물쇠 미표시)"


def test_missing_bearer_still_returns_custom_401_envelope():
    """HTTPBearer(auto_error=True)면 FastAPI 기본 403이 우리 envelope을 가린다 — 막아야 함."""
    client = build_client()

    response = client.get("/api/v1/dashboard/hubs/unregistered")

    assert response.status_code == 401
    assert response.json()["code"] == "DASHBOARD_UNAUTHORIZED"


def test_dev_mode_grants_access_without_authorization_header():
    """헤더 없음 + dev_mode=True → 200 (HTTP 경로).

    dev_mode 우회는 유스케이스의 첫 분기이고 401 판정은 그 뒤에 있어야 한다.
    401을 어댑터/의존성으로 끌어올리면 헤더 없는 dev 요청이 유스케이스에 닿기 전에
    401이 되어 이 경로가 죽는다. 기존 dev_mode 테스트는 유스케이스를 execute()로 직접
    부르거나(HTTP·HTTPBearer 어댑터를 안 탐) 생성자 가드만 검증할 뿐이라, 401이 어댑터로
    올라가는 이 회귀를 아무도 못 잡는다 — 그래서 HTTP 경로로 방어한다.
    """

    class DevAdminRepository:
        def find_any_active_dashboard_admin(self) -> DashboardSession:
            return DashboardSession(
                member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67", email="dev@local", is_platform_admin=True
            )

    app = FastAPI()
    register_error_handlers(app)

    @app.get("/probe")
    def probe(session: DashboardSession = Depends(get_dashboard_admin_session)):
        return {"email": session.email}

    app.state.container = SimpleNamespace(
        resolve_dashboard_session_usecase=ResolveDashboardSessionUsecase(
            token_verifier=None,
            admin_repository=DevAdminRepository(),
            dev_mode=True,
            allow_dev_mode=True,
        )
    )
    client = TestClient(app, raise_server_exceptions=False)

    response = client.get("/probe")  # Authorization 헤더 없음

    assert response.status_code == 200
    assert response.json() == {"email": "dev@local"}
