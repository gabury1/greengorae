"""디바이스 라우터가 **대시보드 관리자 세션**으로 닫혀 있는지 재는 그물.

무엇을 재나: 이 라우터의 아홉 라우트가 자격 없는 요청을 거부하는 것.
왜 이 자격인가: 이 경로의 유일한 호출자는 대시보드다(실측 2026-08-04 — 펌웨어 소스에
      `/devices` 문자열 0건, 허브는 MQTT 로만 말한다). 전에는 전역 `X-API-Key` 한 개로
      막았는데 그 키에는 **누가 눌렀는지가 없다** — 허브 리셋처럼 되돌릴 수 없는 동작에
      감사가 없다는 뜻이다. 세션은 `member_id` 를 싣는다.

NOTE 여기서는 인증 의존성을 **덮지 않는다**(통과 대조군 하나만 예외). `tests/wire/` 는
   게이트를 `dependency_overrides` 로 뚫고 응답 본문만 박제하므로, 게이트가 뒤집혀도
   그쪽은 초록으로 남는다.
"""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_dashboard_admin_session
from app.common.error import AppException, DashboardErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.auth import ResolveDashboardSessionUsecase
from app.core.domain.models.auth.values.session import DashboardSession


class RejectingVerifier:
    """어떤 토큰도 세션으로 안 바꿔 주는 검증기 대역.

    `token_verifier=None` 으로는 이 경로를 못 잰다 — 토큰이 **있을 때만** 검증기를 부르므로
    `None` 이면 거기서 `AttributeError`(500)가 나고, 그건 "인증이 거부했다" 와 다른 사건이다.
    """

    def verify(self, access_token: str):
        raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)


HUB = "AA:BB:CC:DD:EE:FF"
NODE = "11:22:33:44:55:66"
SESSION = DashboardSession(member_id="admin-1", email="admin@example.com", is_platform_admin=True)

# 이 라우터의 라우트 전부 — 쓰기 일곱 + 조회 둘(명령 이력 · 지원 프로토콜 목록).
# 조회를 함께 넣는 이유: 어느 허브에 무슨 명령이 오갔는지는 그 자체로 운영 정보다.
# 본문·쿼리를 채워 두는 이유: 게이트가 그것들보다 **먼저** 걸리는지까지 함께 재려고.
ROUTES: list[tuple[str, str, dict]] = [
    ("get", "/api/v1/devices/protocols", {}),
    ("post", f"/api/v1/devices/hubs/{HUB}/command", {"json": []}),
    ("post", f"/api/v1/devices/hubs/{HUB}/status", {}),
    ("get", f"/api/v1/devices/hubs/{HUB}/commands", {}),
    ("post", f"/api/v1/devices/hubs/{HUB}/test", {"params": {"target": NODE}}),
    (
        "post",
        f"/api/v1/devices/hubs/{HUB}/nodes/{NODE}/set-protocol",
        {"json": {"protocol": "SAMSUNG_AC"}},
    ),
    (
        "post",
        f"/api/v1/devices/hubs/{HUB}/nodes/{NODE}/set-interval",
        {"json": {"interval_sec": 60}},
    ),
    ("post", f"/api/v1/devices/hubs/{HUB}/nodes/{NODE}/reset", {}),
    ("post", f"/api/v1/devices/hubs/{HUB}/reset", {}),
]


def build_client(*, session: DashboardSession | None = None) -> TestClient:
    """게이트만 살아 있는 최소 앱.

    컨테이너에 **유즈케이스를 일부러 넣지 않는다** — 게이트를 통과해 버리면 그 뒤에서
    `AttributeError` 가 나므로 "막혔다" 와 "통과했다" 가 응답으로 갈린다.

    `session` 을 주면 그것으로 통과시킨다(통과 대조군). 안 주면 진짜 인증을 태운다 —
    검증기가 모든 토큰을 거부하므로 어떤 자격도 세션이 되지 못한다.
    """
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = SimpleNamespace(
        api_key="",
        resolve_dashboard_session_usecase=ResolveDashboardSessionUsecase(
            token_verifier=RejectingVerifier(), admin_repository=None
        ),
    )
    if session is not None:
        app.dependency_overrides[get_dashboard_admin_session] = lambda: session
    return TestClient(app, raise_server_exceptions=False)


def error_code(response) -> str:
    # 오류 envelope 는 `code` 를 **최상위**에 싣는다(`{"status":401,"code":"…",…}`).
    return (response.json() or {}).get("code", "")


@pytest.mark.parametrize("method,path,kwargs", ROUTES, ids=lambda v: str(v)[:40])
def test_routes_refuse_a_request_without_a_session(method, path, kwargs):
    """자격 없는 요청은 유즈케이스에 닿기 전에 막힌다."""
    client = build_client()

    response = getattr(client, method)(path, **kwargs)

    assert error_code(response).startswith("DASHBOARD_"), (
        f"{path} 가 대시보드 인증을 안 태웠다 (code={error_code(response)!r}, status={response.status_code})"
    )


@pytest.mark.parametrize("method,path,kwargs", ROUTES, ids=lambda v: str(v)[:40])
def test_routes_refuse_a_bearer_that_does_not_resolve(method, path, kwargs):
    """토큰이 있어도 세션으로 환원되지 않으면 막힌다 (헤더 존재 ≠ 자격)."""
    client = build_client()

    response = getattr(client, method)(path, **kwargs, headers={"Authorization": "Bearer nope"})

    assert error_code(response).startswith("DASHBOARD_"), (
        f"{path} code={error_code(response)!r} status={response.status_code}"
    )


@pytest.mark.parametrize("method,path,kwargs", ROUTES, ids=lambda v: str(v)[:40])
def test_routes_pass_the_gate_with_a_session(method, path, kwargs):
    """세션이 서면 게이트를 지난다.

    게이트 뒤에는 유즈케이스가 없어 500 이 나지만, **인증 계열 코드가 아닌 것**이
    "게이트는 지났다" 의 증거다. 이게 없으면 전부 막아 놓고도 위 둘이 초록이다.
    """
    client = build_client(session=SESSION)

    response = getattr(client, method)(path, **kwargs)

    assert not error_code(response).startswith("DASHBOARD_"), (
        f"{path} 가 유효한 세션을 거부했다 (body={response.text[:200]})"
    )


def test_api_key_header_alone_does_not_open_these_routes():
    """옛 자격(`X-API-Key`)만으로는 더 이상 안 열린다.

    프론트는 아직 이 헤더를 함께 보낸다(`sendSetInterval` 등이 env 키를 얹는다).
    그 헤더가 **자격으로 인정되지 않는 것**이 이 전환의 핵심이라 따로 못박아 둔다.
    """
    client = build_client()

    response = client.post(
        f"/api/v1/devices/hubs/{HUB}/nodes/{NODE}/reset",
        headers={"X-API-Key": "whatever"},
    )

    assert error_code(response).startswith("DASHBOARD_"), (
        f"API 키 헤더만으로 리셋이 열렸다 (code={error_code(response)!r})"
    )
