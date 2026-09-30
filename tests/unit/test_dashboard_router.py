from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import (
    get_dashboard_admin_session,
    get_manual_control_usecase,
)
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.control.manual_control_usecase import ManualControlResult
from app.core.ports.external.dashboard_auth import DashboardSession

# GET `/stores/{store_id}` 는 path 를 `UUID` 로 받는다 — 비-UUID 는 라우터에서 422 로
# 걸려 유즈케이스까지 오지 않는다(`test_dashboard_router_path_validation.py`).
# `/commands` 갈래는 아직 `str` 이라 그쪽 테스트는 `"store-1"` 을 그대로 쓴다.
_STORE_ID = "11111111-1111-4111-8111-111111111111"


class FakeManualControlUsecase:
    def __init__(self):
        self.calls = []

    async def execute(self, *, store_id: str, admin: DashboardSession, **command):
        # 라우터가 DTO 를 풀어 낱개로 넘기는지 그대로 받아 본다 — 통째로 넘기면 여기서 터진다.
        self.calls.append({"store_id": store_id, "admin": admin, **command})
        return ManualControlResult(
            control_request_id="control-request-1",
            command_id="device-command-1",
            status="FAILED",
        )


def build_test_client(manual_usecase) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardSession(
        member_id="member-1",
        email="admin@example.com",
        is_platform_admin=True,
    )
    app.dependency_overrides[get_manual_control_usecase] = lambda: manual_usecase
    return TestClient(app)


def test_dashboard_manual_control_endpoint_returns_failed_status_in_success_envelope():
    manual_usecase = FakeManualControlUsecase()
    client = build_test_client(manual_usecase)

    response = client.post(
        "/api/v1/dashboard/stores/store-1/commands",
        json={
            "aircon_id": "aircon-1",
            "power": "OFF",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": 200,
        "data": {
            "control_request_id": "control-request-1",
            "command_id": "device-command-1",
            "status": "FAILED",
        },
        "message": None,
    }
    # 라우터가 경로·본문·세션을 각각 제 자리로 풀어 넘긴다.
    call = manual_usecase.calls[0]
    assert call["store_id"] == "store-1"
    assert call["aircon_id"] == "aircon-1"
    assert call["power"] == "OFF"
    assert call["admin"].member_id == "member-1"


def test_dashboard_store_list_passes_latest_metric_through():
    """BE5: 라우터가 latest_metric=None을 하드코딩하지 않고 모델값을 통과시킨다."""
    from app.common.dependencies import get_dashboard_list_stores_usecase
    from app.core.application.store.store.list_stores_usecase import (
        StoreListResult,
        StoreSummaryResult,
    )
    from app.core.ports.contracts.dashboard import DeviceSummaryView, MetricView, StoreSummaryView

    class FakeListStoresUsecase:
        def execute(self):
            return StoreListResult(items=[StoreSummaryResult.of(view) for view in self._views()])

        @staticmethod
        def _views():
            return [
                StoreSummaryView(
                    id="store-1",
                    name="카페 서늘",
                    region="서울",
                    status="ACTIVE",
                    latest_metric=MetricView(
                        temperature_c=24.5,
                        humidity_percent=51.0,
                        measured_at="2026-06-11T10:00:00+00:00",
                    ),
                    devices=DeviceSummaryView(
                        online_hub_count=1,
                        total_hub_count=1,
                        online_node_count=2,
                        total_node_count=2,
                    ),
                )
            ]

    client = build_test_client(FakeManualControlUsecase())
    client.app.dependency_overrides[get_dashboard_list_stores_usecase] = lambda: FakeListStoresUsecase()

    response = client.get("/api/v1/dashboard/stores")

    assert response.status_code == 200
    item = response.json()["data"]["items"][0]
    assert item["latest_metric"] == {
        "temperature_c": 24.5,
        "humidity_percent": 51.0,
        "measured_at": "2026-06-11T10:00:00+00:00",
    }


def test_dashboard_store_detail_passes_latest_metric_through():
    """B-b: 상세 라우터가 latest_metric=None을 하드코딩하지 않고 모델값을 통과시킨다."""
    from app.common.dependencies import get_dashboard_store_detail_usecase
    from app.core.ports.contracts.dashboard import MetricView, StoreDetailView

    class FakeGetStoreDetailUsecase:
        def execute(self, store_id: str):
            return StoreDetailView(
                id=store_id,
                name="카페 서늘",
                address="서울 어딘가",
                region="서울",
                store_type="CAFE",
                status="ACTIVE",
                latest_metric=MetricView(
                    temperature_c=24.5,
                    humidity_percent=51.0,
                    measured_at="2026-06-11T10:00:00+00:00",
                ),
            )

    client = build_test_client(FakeManualControlUsecase())
    client.app.dependency_overrides[get_dashboard_store_detail_usecase] = lambda: FakeGetStoreDetailUsecase()

    response = client.get(f"/api/v1/dashboard/stores/{_STORE_ID}")

    assert response.status_code == 200
    assert response.json()["data"]["latest_metric"] == {
        "temperature_c": 24.5,
        "humidity_percent": 51.0,
        "measured_at": "2026-06-11T10:00:00+00:00",
    }


def test_dashboard_store_detail_includes_owner():
    from app.common.dependencies import get_dashboard_store_detail_usecase
    from app.core.ports.contracts.dashboard import StoreDetailView, StoreOwnerView

    class FakeGetStoreDetailUsecase:
        def execute(self, store_id: str):
            return StoreDetailView(
                id=store_id,
                name="카페 서늘",
                address="서울 어딘가",
                region="서울",
                store_type="CAFE",
                status="ACTIVE",
                owner=StoreOwnerView(
                    member_id="member-owner-1",
                    name="김사장",
                    email="owner@example.com",
                    phone="010-0000-0000",
                ),
                owners=[
                    StoreOwnerView(
                        member_id="member-owner-1",
                        name="김사장",
                        email="owner@example.com",
                        phone="010-0000-0000",
                    ),
                    StoreOwnerView(
                        member_id="member-owner-2",
                        name="박사장",
                        email="owner2@example.com",
                        phone=None,
                    ),
                ],
            )

    client = build_test_client(FakeManualControlUsecase())
    client.app.dependency_overrides[get_dashboard_store_detail_usecase] = lambda: FakeGetStoreDetailUsecase()

    response = client.get(f"/api/v1/dashboard/stores/{_STORE_ID}")

    assert response.status_code == 200
    assert response.json()["data"]["owner"] == {
        "member_id": "member-owner-1",
        "name": "김사장",
        "email": "owner@example.com",
        "phone": "010-0000-0000",
    }
    # 공동소유 매장은 소유자 전원이 `owners` 로 나간다 — `owner` 는 그 첫 번째다.
    assert response.json()["data"]["owners"] == [
        {
            "member_id": "member-owner-1",
            "name": "김사장",
            "email": "owner@example.com",
            "phone": "010-0000-0000",
        },
        {
            "member_id": "member-owner-2",
            "name": "박사장",
            "email": "owner2@example.com",
            "phone": None,
        },
    ]


def test_dashboard_store_detail_includes_aircon_model():
    """codex P1 회귀: 상세 응답의 aircon 객체에 model이 포함되고 500이 나지 않는다.

    라우터가 aircon.model을 읽는데 AirconView에 model 필드가 없으면
    AttributeError → 500. 에어컨이 하나라도 있는 매장 상세가 전부 깨진다.
    """
    from app.common.dependencies import get_dashboard_store_detail_usecase
    from app.core.ports.contracts.dashboard import AirconView, StoreDetailView

    class FakeGetStoreDetailUsecase:
        def execute(self, store_id: str):
            return StoreDetailView(
                id=store_id,
                name="카페 서늘",
                address="서울 어딘가",
                region="서울",
                store_type="CAFE",
                status="ACTIVE",
                aircons=[
                    AirconView(
                        id="aircon-1",
                        name="홀",
                        brand="WINIA",
                        protocol="TCL112AC",
                        status="ACTIVE",
                        model="AP-2024",
                        install_location="홀 남측",
                    )
                ],
            )

    client = build_test_client(FakeManualControlUsecase())
    client.app.dependency_overrides[get_dashboard_store_detail_usecase] = lambda: FakeGetStoreDetailUsecase()

    response = client.get(f"/api/v1/dashboard/stores/{_STORE_ID}")

    assert response.status_code == 200
    aircon = response.json()["data"]["aircons"][0]
    assert aircon["model"] == "AP-2024"
