"""대시보드 인증의 Security() 전환 검증.

Depends → Security + HTTPBearer 스키마로 전환하면 OpenAPI 문서에 보안 요구가
선언되어 Swagger UI에 자물쇠/Authorize 버튼이 생긴다. 런타임 동작(Bearer 검증,
dev 모드, 401 envelope)은 변하지 않아야 한다.
"""

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.dashboard import VerifyDashboardAdminUsecase


def build_client() -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    # 헤더 추출 → 401 경로 검증에 필요한 최소 컨테이너
    app.state.container = SimpleNamespace(
        verify_dashboard_admin_usecase=VerifyDashboardAdminUsecase(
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
