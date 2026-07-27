"""디바이스 관리 라우터 path param UUID 검증 테스트.

라우터가 path param을 str로 받아 핸들러 안에서 UUID()로 변환하면,
비-UUID 입력 시 ValueError가 새어나가 500이 된다. path param을 UUID 타입으로
선언하면 FastAPI가 422(VALIDATION_ERROR envelope)로 거른다.
"""

from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import (
    get_dashboard_admin_session,
    get_list_aircons_with_nodes_usecase,
    get_pair_nodes_with_aircon_usecase,
)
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


def build_test_client(list_aircons_usecase=None, pair_usecase=None) -> TestClient:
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
