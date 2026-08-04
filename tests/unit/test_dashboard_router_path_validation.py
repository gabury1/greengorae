"""대시보드 라우터 path param UUID 검증 테스트.

라우터가 path param을 str로 받아 핸들러 안에서 UUID()로 변환하면,
비-UUID 입력 시 ValueError가 새어나가 500이 된다. path param을 UUID 타입으로
선언하면 FastAPI가 422(VALIDATION_ERROR envelope)로 거른다.

매장 조회 갈래(`GET /stores/{store_id}` · `GET /stores/{store_id}/schedule`)는
포트가 `str` 계약이라, 라우터가 `UUID` 로 받고 경계에서 `str()` 로 접는다 —
그래서 "422 로 걸린다"와 "유즈케이스가 여전히 `str` 을 받는다"를 함께 잰다.
"""

from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import (
    get_dashboard_admin_session,
    get_dashboard_store_detail_usecase,
    get_get_store_schedule_usecase,
    get_list_aircons_with_nodes_usecase,
    get_pair_nodes_with_aircon_usecase,
)
from app.common.error import AppException, StoreErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.ports.external.dashboard_auth import DashboardSession


class FakeListAirconsUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, store_id):
        self.calls.append(store_id)
        return []


class FakePairNodesUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, aircon_id, nodes):
        self.calls.append((aircon_id, nodes))


class FakeNotFoundUsecase:
    """호출된 store_id 를 기록하고 '없음' 도메인 에러를 던진다.

    상세 응답 DTO 를 통째로 흉내 내지 않으려고 404 경로를 쓴다 — 이 테스트가 재는
    것은 응답 본문이 아니라 (1) 비-UUID 가 유즈케이스까지 오지 못한다 (2) 유효
    UUID 는 `str` 로 도착한다, 둘뿐이다.
    """

    def __init__(self, error_code):
        self.calls = []
        self._error_code = error_code

    def execute(self, store_id):
        self.calls.append(store_id)
        raise AppException(self._error_code)


def build_test_client(
    list_aircons_usecase=None,
    pair_usecase=None,
    store_detail_usecase=None,
    store_schedule_usecase=None,
) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardSession(
        member_id="member-1",
        email="admin@example.com",
        is_platform_admin=True,
    )
    if list_aircons_usecase is not None:
        app.dependency_overrides[get_list_aircons_with_nodes_usecase] = lambda: list_aircons_usecase
    if pair_usecase is not None:
        app.dependency_overrides[get_pair_nodes_with_aircon_usecase] = lambda: pair_usecase
    if store_detail_usecase is not None:
        app.dependency_overrides[get_dashboard_store_detail_usecase] = lambda: store_detail_usecase
    if store_schedule_usecase is not None:
        app.dependency_overrides[get_get_store_schedule_usecase] = lambda: store_schedule_usecase
    return TestClient(app, raise_server_exceptions=False)


def test_invalid_store_id_returns_422_not_500():
    client = build_test_client(list_aircons_usecase=FakeListAirconsUsecase())

    response = client.get("/api/v1/dashboard/stores/not-a-uuid/aircons")

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_valid_store_id_reaches_usecase():
    usecase = FakeListAirconsUsecase()
    client = build_test_client(list_aircons_usecase=usecase)
    store_id = uuid4()

    response = client.get(f"/api/v1/dashboard/stores/{store_id}/aircons")

    assert response.status_code == 200
    assert usecase.calls == [store_id]


def test_invalid_node_id_in_pair_body_returns_422_not_500():
    client = build_test_client(pair_usecase=FakePairNodesUsecase())
    store_id, aircon_id = uuid4(), uuid4()

    response = client.patch(
        f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon_id}/nodes",
        json={"nodes": [{"node_type": "SENSOR_NODE", "node_id": "not-a-uuid"}]},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_invalid_store_id_in_store_detail_returns_422_not_500():
    usecase = FakeNotFoundUsecase(StoreErrorCode.DASHBOARD_STORE_NOT_FOUND)
    client = build_test_client(store_detail_usecase=usecase)

    response = client.get("/api/v1/dashboard/stores/not-a-uuid")

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
    # 유즈케이스까지 오지 못했다는 것이 이 테스트의 본체다 — 전에는 여기 도착해서
    # 비-UUID 가 SQL 로 실려 나갔다.
    assert usecase.calls == []


def test_valid_store_id_reaches_store_detail_usecase_as_str():
    usecase = FakeNotFoundUsecase(StoreErrorCode.DASHBOARD_STORE_NOT_FOUND)
    client = build_test_client(store_detail_usecase=usecase)
    store_id = uuid4()

    response = client.get(f"/api/v1/dashboard/stores/{store_id}")

    assert response.status_code == 404
    # 포트 `StoreQueries.get_store_detail(store_id: str)` 계약이 안 깨졌다는 증거.
    assert usecase.calls == [str(store_id)]


def test_invalid_store_id_in_store_schedule_returns_422_not_500():
    usecase = FakeNotFoundUsecase(StoreErrorCode.STORE_NOT_FOUND)
    client = build_test_client(store_schedule_usecase=usecase)

    response = client.get("/api/v1/dashboard/stores/not-a-uuid/schedule")

    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert usecase.calls == []


def test_valid_store_id_reaches_store_schedule_usecase_as_str():
    usecase = FakeNotFoundUsecase(StoreErrorCode.STORE_NOT_FOUND)
    client = build_test_client(store_schedule_usecase=usecase)
    store_id = uuid4()

    response = client.get(f"/api/v1/dashboard/stores/{store_id}/schedule")

    assert response.status_code == 404
    assert usecase.calls == [str(store_id)]
