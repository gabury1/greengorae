"""디바이스 라우터의 API 키 게이트가 fail-closed 인지 재는 그물.

무엇을 재나: **키가 설정되지 않은 환경에서 허브·노드 제어 요청이 통과하지 않는 것**.
왜 재나: 이 라우트들은 허브 리셋·노드 리셋처럼 되돌릴 수 없는 물리 동작을 낸다.
      전에는 `get_api_key_verifier`(선택적 게이트)를 써서 `TEMPIO_API_KEY` 가 비어 있으면
      **인증 없이 통과**했다. 그 검증자의 fail-closed 짝이 같은 파일에 이미 있었고,
      그쪽 주석이 *"보안이 켜져야 할 엔드포인트가 무방비로 열리는 사고를 막는"* 이라고
      스스로 목적을 적어 뒀는데도 이 라우터만 안 쓰고 있었다.

⚠️ 여기서는 인증 의존성을 **덮지 않는다.** `tests/wire/` 는 게이트를 `dependency_overrides`
   로 뚫고 응답 본문만 박제하므로, 게이트 자체가 뒤집혀도 그쪽은 초록으로 남는다.
"""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router

HUB = "AA:BB:CC:DD:EE:FF"
NODE = "11:22:33:44:55:66"
API_KEY = "test-api-key"

# 되돌릴 수 없는 물리 동작을 내는 쓰기 라우트 전부. `(method, path, kwargs)`.
# 본문·쿼리는 게이트가 그것들보다 **먼저** 걸리는지까지 함께 재도록 일부러 채워 둔다.
WRITE_ROUTES: list[tuple[str, str, dict]] = [
    ("post", f"/api/v1/devices/hubs/{HUB}/command", {"json": []}),
    ("post", f"/api/v1/devices/hubs/{HUB}/status", {}),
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


def build_client(api_key: str) -> TestClient:
    """게이트만 살아 있는 최소 앱.

    컨테이너에 **유즈케이스를 일부러 넣지 않는다** — 게이트를 통과해 버리면 그 뒤에서
    `AttributeError` 가 나므로, "막혔다" 와 "통과했다" 가 응답으로 갈린다.
    """
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = SimpleNamespace(api_key=api_key)
    return TestClient(app, raise_server_exceptions=False)


def error_code(response) -> str:
    # 오류 envelope 는 `code` 를 **최상위**에 싣는다(`{"status":401,"code":"INVALID_API_KEY",…}`).
    # `error` 는 HTTP 사유구(`"Unauthorized"`)라 그쪽을 파면 코드가 안 나온다.
    return (response.json() or {}).get("code", "")


@pytest.mark.parametrize("method,path,kwargs", WRITE_ROUTES, ids=lambda v: str(v)[:40])
def test_write_routes_refuse_when_api_key_is_not_configured(method, path, kwargs):
    """키 미설정 = 설정 오류다. 통과가 아니라 거부여야 한다."""
    client = build_client(api_key="")

    response = getattr(client, method)(path, **kwargs)

    assert error_code(response) == "AUTH_CONFIG_NOT_READY", (
        f"{path} 가 키 미설정 환경에서 게이트를 통과했다 "
        f"(status={response.status_code}, body={response.text[:200]})"
    )


@pytest.mark.parametrize("method,path,kwargs", WRITE_ROUTES, ids=lambda v: str(v)[:40])
def test_write_routes_refuse_when_header_is_missing(method, path, kwargs):
    """키가 설정돼 있으면 헤더 없는 요청은 401 이다 (기존 동작 — 회귀 방지)."""
    client = build_client(api_key=API_KEY)

    response = getattr(client, method)(path, **kwargs)

    assert response.status_code == 401, f"{path} status={response.status_code}"
    assert error_code(response) == "INVALID_API_KEY"


@pytest.mark.parametrize("method,path,kwargs", WRITE_ROUTES, ids=lambda v: str(v)[:40])
def test_write_routes_refuse_a_wrong_key(method, path, kwargs):
    """틀린 키도 401 이다."""
    client = build_client(api_key=API_KEY)

    response = getattr(client, method)(path, **kwargs, headers={"X-API-Key": "wrong"})

    assert response.status_code == 401, f"{path} status={response.status_code}"
    assert error_code(response) == "INVALID_API_KEY"


@pytest.mark.parametrize("method,path,kwargs", WRITE_ROUTES, ids=lambda v: str(v)[:40])
def test_write_routes_pass_the_gate_with_a_correct_key(method, path, kwargs):
    """맞는 키는 게이트를 지난다.

    게이트 뒤에는 유즈케이스가 없어 500 이 나지만, **인증 계열 코드가 아닌 것**이
    "게이트는 지났다" 의 증거다. 이게 없으면 게이트를 전부 막아 놓고도 위 셋이 초록이다.
    """
    client = build_client(api_key=API_KEY)

    response = getattr(client, method)(path, **kwargs, headers={"X-API-Key": API_KEY})

    assert error_code(response) not in ("INVALID_API_KEY", "AUTH_CONFIG_NOT_READY"), (
        f"{path} 가 맞는 키를 거부했다 (body={response.text[:200]})"
    )
