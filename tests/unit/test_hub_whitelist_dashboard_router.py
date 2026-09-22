"""`dashboard_router` 허브 화이트리스트 네 경로 — 에러 코드 → HTTP 상태 매핑 + 인증 게이트.

성공 응답 넷의 바이트는 `tests/wire/test_wire_dashboard.py` 가 스냅샷으로 박제하고,
이 파일은 실패 갈래와 인증 게이트를 상태 코드로만 잰다(본문 바이트까지 박제하면
에러 케이스마다 스냅샷 파일이 하나씩 늘어 유지비만 커진다).
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import (
    get_dashboard_admin_session,
    get_get_hub_whitelist_usecase,
    get_place_node_on_hub_usecase,
    get_sync_hub_whitelist_usecase,
    get_unplace_node_from_hub_usecase,
)
from app.common.error import AppException, DeviceErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.auth import ResolveDashboardSessionUsecase
from app.core.domain.models.auth.values.session import DashboardSession

BASE = "/api/v1/dashboard"
STORE_ID = str(uuid4())
HUB_ID = str(uuid4())
NODE_ID = str(uuid4())
ADMIN = DashboardSession(member_id="admin-router-test", email="admin@example.com", is_platform_admin=True)


class _SyncRaisingUsecase:
    """`GetHubWhitelistUsecase.execute` 는 동기다 — 그대로 흉내낸다."""

    def __init__(self, exc: BaseException):
        self.exc = exc

    def execute(self, *args, **kwargs):
        raise self.exc


class _AsyncRaisingUsecase:
    """배치·되돌리기·동기화 셋은 `async def execute` 다."""

    def __init__(self, exc: BaseException):
        self.exc = exc

    async def execute(self, *args, **kwargs):
        raise self.exc


def _authed_app() -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(api_v1_router)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: ADMIN
    return app


def _client(app: FastAPI) -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


# ---------------------------------------------------------------------------
# 에러 코드 → HTTP 상태 매핑
# ---------------------------------------------------------------------------

_PLACE_ERROR_CASES = [
    (DeviceErrorCode.HUB_NOT_FOUND, 404),
    (DeviceErrorCode.DEVICE_NOT_REGISTERED, 404),
    (DeviceErrorCode.DEVICE_RETIRED, 409),
    (DeviceErrorCode.DEVICE_TYPE_MISMATCH, 409),
    (DeviceErrorCode.NODE_PLACED_ON_OTHER_HUB, 409),
    (DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED, 409),
    (DeviceErrorCode.NODE_PLACEMENT_CONFLICT, 409),
]


@pytest.mark.parametrize("error_code, expected_status", _PLACE_ERROR_CASES)
def test_place_node_on_hub_error_mapping(error_code, expected_status):
    app = _authed_app()
    app.dependency_overrides[get_place_node_on_hub_usecase] = lambda: _AsyncRaisingUsecase(
        AppException(error_code)
    )

    response = _client(app).post(
        f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/nodes",
        json={"mac_address": "AA:BB:CC:DD:EE:01"},
    )

    assert response.status_code == expected_status
    assert response.json()["code"] == error_code.name


# 되돌리기 실패 코드 둘.
_UNPLACE_ERROR_CASES = [
    (DeviceErrorCode.HUB_NOT_FOUND, 404),
    (DeviceErrorCode.NODE_NOT_CONNECTED, 404),
]


@pytest.mark.parametrize("error_code, expected_status", _UNPLACE_ERROR_CASES)
def test_unplace_node_from_hub_error_mapping(error_code, expected_status):
    app = _authed_app()
    app.dependency_overrides[get_unplace_node_from_hub_usecase] = lambda: _AsyncRaisingUsecase(
        AppException(error_code)
    )

    response = _client(app).delete(f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/nodes/{NODE_ID}")

    assert response.status_code == expected_status
    assert response.json()["code"] == error_code.name


# 동기화는 매장 경계·한도 초과 둘.
_SYNC_ERROR_CASES = [
    (DeviceErrorCode.HUB_NOT_FOUND, 404),
    (DeviceErrorCode.HUB_NODE_LIMIT_EXCEEDED, 409),
]


@pytest.mark.parametrize("error_code, expected_status", _SYNC_ERROR_CASES)
def test_sync_hub_whitelist_error_mapping(error_code, expected_status):
    app = _authed_app()
    app.dependency_overrides[get_sync_hub_whitelist_usecase] = lambda: _AsyncRaisingUsecase(
        AppException(error_code)
    )

    response = _client(app).post(f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/whitelist/sync")

    assert response.status_code == expected_status
    assert response.json()["code"] == error_code.name


def test_get_hub_whitelist_store_boundary_is_404():
    app = _authed_app()
    app.dependency_overrides[get_get_hub_whitelist_usecase] = lambda: _SyncRaisingUsecase(
        AppException(DeviceErrorCode.HUB_NOT_FOUND)
    )

    response = _client(app).get(f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/whitelist")

    assert response.status_code == 404
    assert response.json()["code"] == "HUB_NOT_FOUND"


# ---------------------------------------------------------------------------
# 인증 게이트 — 넷 다 관리자 세션 없으면 401
# ---------------------------------------------------------------------------


def _unauthed_app() -> FastAPI:
    """`get_dashboard_admin_session` 을 실물 그대로 둔다 — Authorization 헤더가 없으면 401.

    `test_dashboard_security_scheme.py::build_client` 와 같은 최소 컨테이너 — 헤더 추출
    → 401 경로가 요구하는 `resolve_dashboard_session_usecase` 하나만 채운다.
    """
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(api_v1_router)
    app.state.container = SimpleNamespace(
        resolve_dashboard_session_usecase=ResolveDashboardSessionUsecase(
            token_verifier=None, admin_repository=None
        )
    )
    return app


@pytest.mark.parametrize(
    "method, path",
    [
        ("POST", f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/nodes"),
        ("DELETE", f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/nodes/{NODE_ID}"),
        ("POST", f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/whitelist/sync"),
        ("GET", f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/whitelist"),
    ],
)
def test_missing_auth_is_401(method, path):
    app = _unauthed_app()
    client = _client(app)

    response = client.request(
        method, path, json={"mac_address": "AA:BB:CC:DD:EE:01"} if method == "POST" else None
    )

    assert response.status_code == 401


# ---------------------------------------------------------------------------
# MAC 정규화가 실제로 유즈케이스까지 이어지는가 + 409 detail
# ---------------------------------------------------------------------------


class _CapturingAsyncUsecase:
    """호출 인자를 그대로 기록하는 대역 — "무엇이 넘어왔나" 를 재는 자리다."""

    def __init__(self, result=None):
        self.result = result
        self.calls: list[dict] = []

    async def execute(self, **kwargs):
        self.calls.append(kwargs)
        return self.result


def test_a_lowercase_mac_request_reaches_the_usecase_as_canonical_uppercase():
    """`PlaceNodeOnHubRequest` 의 field_validator 가 DTO 단계에서 이미 canonical 로 접는다.

    이 검증이 없으면 소문자가 그대로 유즈케이스까지 내려가 원자에서 IntegrityError(500)로
    샌다(실 DB 재현은 `tests/integration/test_hub_whitelist_mac_normalization_db.py`).
    여기서는 라우터가 DTO 가 접은 값을 있는 그대로(변형 없이) 유즈케이스에 넘기는지만 잰다.
    """
    app = _authed_app()
    usecase = _CapturingAsyncUsecase()
    app.dependency_overrides[get_place_node_on_hub_usecase] = lambda: usecase

    response = _client(app).post(
        f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/nodes",
        json={"mac_address": "aa:bb:cc:dd:ee:01"},
    )

    assert response.status_code == 200
    assert len(usecase.calls) == 1
    call = usecase.calls[0]
    assert call["actor_member_id"] == ADMIN.member_id
    assert str(call["store_id"]) == STORE_ID
    assert str(call["hub_id"]) == HUB_ID
    assert call["mac_address"] == "AA:BB:CC:DD:EE:01"


def test_unplace_node_from_hub_passes_the_actor_member_id():
    """되돌리기도 배치와 같은 감사 재료(`actor_member_id`)를 유즈케이스에 넘긴다."""
    app = _authed_app()
    usecase = _CapturingAsyncUsecase()
    app.dependency_overrides[get_unplace_node_from_hub_usecase] = lambda: usecase

    response = _client(app).delete(f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/nodes/{NODE_ID}")

    assert response.status_code == 200
    assert len(usecase.calls) == 1
    call = usecase.calls[0]
    assert call["actor_member_id"] == ADMIN.member_id
    assert str(call["store_id"]) == STORE_ID
    assert str(call["hub_id"]) == HUB_ID
    assert str(call["node_id"]) == NODE_ID


def test_sync_hub_whitelist_passes_the_actor_member_id():
    """동기화도 같은 감사 재료(`actor_member_id`)를 유즈케이스에 넘긴다."""
    app = _authed_app()
    usecase = _CapturingAsyncUsecase()
    app.dependency_overrides[get_sync_hub_whitelist_usecase] = lambda: usecase

    response = _client(app).post(f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/whitelist/sync")

    assert response.status_code == 200
    assert len(usecase.calls) == 1
    call = usecase.calls[0]
    assert call["actor_member_id"] == ADMIN.member_id
    assert str(call["store_id"]) == STORE_ID
    assert str(call["hub_id"]) == HUB_ID


def test_a_malformed_mac_request_is_422_before_reaching_the_usecase():
    app = _authed_app()
    usecase = _CapturingAsyncUsecase()
    app.dependency_overrides[get_place_node_on_hub_usecase] = lambda: usecase

    response = _client(app).post(
        f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/nodes",
        json={"mac_address": "not-a-mac"},
    )

    assert response.status_code == 422
    assert usecase.calls == []  # 형식 오류는 유즈케이스에 안 닿는다


def test_a_hyphenated_mac_request_is_normalized_to_canonical_colon_form():
    """현장 표기(`AA-BB-CC-DD-EE-FF`)도 받아야 한다.

    `common/mac.py` 의 전역 정규화(`canonical_mac`)는 콜론만 벗겨내고 하이픈은 모른다 —
    그걸 고치면 다른 채널(예: RegisterDeviceRequest)의 규칙까지 바뀐다. 그래서 이
    DTO 의 validator 에서만 하이픈을 콜론으로 바꾼 뒤 `_validate_mac` 에 넘긴다.
    """
    app = _authed_app()
    usecase = _CapturingAsyncUsecase()
    app.dependency_overrides[get_place_node_on_hub_usecase] = lambda: usecase

    response = _client(app).post(
        f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/nodes",
        json={"mac_address": "aa-bb-cc-dd-ee-01"},
    )

    assert response.status_code == 200
    assert usecase.calls[0]["mac_address"] == "AA:BB:CC:DD:EE:01"


def test_node_placed_on_other_hub_detail_carries_the_existing_hub_and_node():
    """응답 본문에 어느 허브·어느 노드인지가 실려야 한다."""
    other_hub_id = str(uuid4())
    existing_node_id = str(uuid4())
    app = _authed_app()
    app.dependency_overrides[get_place_node_on_hub_usecase] = lambda: _AsyncRaisingUsecase(
        AppException(
            DeviceErrorCode.NODE_PLACED_ON_OTHER_HUB,
            detail=f"이미 다른 허브({other_hub_id})에 배치된 노드입니다(node_id={existing_node_id})",
        )
    )

    response = _client(app).post(
        f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/nodes",
        json={"mac_address": "AA:BB:CC:DD:EE:01"},
    )

    assert response.status_code == 409
    body = response.json()
    assert other_hub_id in body["message"]
    assert existing_node_id in body["message"]
