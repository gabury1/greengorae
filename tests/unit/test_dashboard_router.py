from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import (
    get_dashboard_admin_session,
    get_dashboard_manual_control_usecase,
    get_dashboard_savings_estimate_usecase,
)
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.domain.models import DashboardManualControlResult, DashboardSavingsEstimate
from app.core.ports.external.dashboard_auth import DashboardAdminSession


class FakeSavingsEstimateUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, store_id: str, period: str):
        self.calls.append((store_id, period))
        return DashboardSavingsEstimate(
            period=period,
            estimated_kwh=1.5,
            avoided_runtime_min=45,
            assumed_power_kw=3.6,
            ac_count=3,
            confidence="low",
            method="control_decision_reasoning_based",
            basis="ACK 된 자동제어 판단의 avoided_runtime_min과 에어컨 rated_kw 기준 추정",
            is_metered=False,
        )


class FakeManualControlUsecase:
    def __init__(self):
        self.calls = []

    async def execute(self, store_id: str, request, admin: DashboardAdminSession):
        self.calls.append((store_id, request, admin))
        return DashboardManualControlResult(
            control_request_id="control-request-1",
            command_id="device-command-1",
            status="FAILED",
        )


def build_test_client(savings_usecase, manual_usecase) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardAdminSession(
        member_id="member-1",
        email="admin@example.com",
    )
    app.dependency_overrides[get_dashboard_savings_estimate_usecase] = lambda: savings_usecase
    app.dependency_overrides[get_dashboard_manual_control_usecase] = lambda: manual_usecase
    return TestClient(app)


def test_dashboard_savings_estimate_endpoint_returns_success_envelope():
    savings_usecase = FakeSavingsEstimateUsecase()
    manual_usecase = FakeManualControlUsecase()
    client = build_test_client(savings_usecase, manual_usecase)

    response = client.get("/api/v1/dashboard/stores/store-1/savings-estimate?period=today")

    assert response.status_code == 200
    assert response.json() == {
        "status": 200,
        "data": {
            "period": "today",
            "estimated_kwh": 1.5,
            "avoided_runtime_min": 45,
            "assumed_power_kw": 3.6,
            "ac_count": 3,
            "confidence": "low",
            "method": "control_decision_reasoning_based",
            "basis": "ACK 된 자동제어 판단의 avoided_runtime_min과 에어컨 rated_kw 기준 추정",
            "is_metered": False,
        },
        "message": None,
    }
    assert savings_usecase.calls == [("store-1", "today")]


def test_dashboard_manual_control_endpoint_returns_failed_status_in_success_envelope():
    savings_usecase = FakeSavingsEstimateUsecase()
    manual_usecase = FakeManualControlUsecase()
    client = build_test_client(savings_usecase, manual_usecase)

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
    assert manual_usecase.calls[0][0] == "store-1"
    assert manual_usecase.calls[0][1].aircon_id == "aircon-1"
    assert manual_usecase.calls[0][2].member_id == "member-1"


def test_dashboard_store_list_passes_latest_metric_through():
    """BE5: 라우터가 latest_metric=None을 하드코딩하지 않고 모델값을 통과시킨다."""
    from app.common.dependencies import get_dashboard_list_stores_usecase
    from app.core.domain.models import (
        DashboardDeviceSummary,
        DashboardMetric,
        DashboardStoreSummary,
    )

    class FakeListStoresUsecase:
        def execute(self):
            return [
                DashboardStoreSummary(
                    id="store-1",
                    name="카페 서늘",
                    region="서울",
                    status="ACTIVE",
                    latest_metric=DashboardMetric(
                        temperature_c=24.5,
                        humidity_percent=51.0,
                        measured_at="2026-06-11T10:00:00+00:00",
                    ),
                    devices=DashboardDeviceSummary(
                        online_hub_count=1,
                        total_hub_count=1,
                        online_node_count=2,
                        total_node_count=2,
                    ),
                )
            ]

    client = build_test_client(FakeSavingsEstimateUsecase(), FakeManualControlUsecase())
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
    from app.core.domain.models import DashboardMetric, DashboardStoreDetail

    class FakeGetStoreDetailUsecase:
        def execute(self, store_id: str):
            return DashboardStoreDetail(
                id=store_id,
                name="카페 서늘",
                address="서울 어딘가",
                region="서울",
                store_type="CAFE",
                status="ACTIVE",
                latest_metric=DashboardMetric(
                    temperature_c=24.5,
                    humidity_percent=51.0,
                    measured_at="2026-06-11T10:00:00+00:00",
                ),
            )

    client = build_test_client(FakeSavingsEstimateUsecase(), FakeManualControlUsecase())
    client.app.dependency_overrides[get_dashboard_store_detail_usecase] = lambda: FakeGetStoreDetailUsecase()

    response = client.get("/api/v1/dashboard/stores/store-1")

    assert response.status_code == 200
    assert response.json()["data"]["latest_metric"] == {
        "temperature_c": 24.5,
        "humidity_percent": 51.0,
        "measured_at": "2026-06-11T10:00:00+00:00",
    }


def test_dashboard_store_detail_includes_owner():
    from app.common.dependencies import get_dashboard_store_detail_usecase
    from app.core.domain.models import DashboardStoreDetail, DashboardStoreOwner

    class FakeGetStoreDetailUsecase:
        def execute(self, store_id: str):
            return DashboardStoreDetail(
                id=store_id,
                name="카페 서늘",
                address="서울 어딘가",
                region="서울",
                store_type="CAFE",
                status="ACTIVE",
                owner=DashboardStoreOwner(
                    member_id="member-owner-1",
                    name="김사장",
                    email="owner@example.com",
                    phone="010-0000-0000",
                ),
                owners=[
                    DashboardStoreOwner(
                        member_id="member-owner-1",
                        name="김사장",
                        email="owner@example.com",
                        phone="010-0000-0000",
                    ),
                    DashboardStoreOwner(
                        member_id="member-owner-2",
                        name="박사장",
                        email="owner2@example.com",
                        phone=None,
                    ),
                ],
            )

    client = build_test_client(FakeSavingsEstimateUsecase(), FakeManualControlUsecase())
    client.app.dependency_overrides[get_dashboard_store_detail_usecase] = lambda: FakeGetStoreDetailUsecase()

    response = client.get("/api/v1/dashboard/stores/store-1")

    assert response.status_code == 200
    assert response.json()["data"]["owner"] == {
        "member_id": "member-owner-1",
        "name": "김사장",
        "email": "owner@example.com",
        "phone": "010-0000-0000",
    }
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

    라우터가 aircon.model을 읽는데 DashboardAircon에 model 필드가 없으면
    AttributeError → 500. 에어컨이 하나라도 있는 매장 상세가 전부 깨진다.
    """
    from app.common.dependencies import get_dashboard_store_detail_usecase
    from app.core.domain.models import DashboardAircon, DashboardStoreDetail

    class FakeGetStoreDetailUsecase:
        def execute(self, store_id: str):
            return DashboardStoreDetail(
                id=store_id,
                name="카페 서늘",
                address="서울 어딘가",
                region="서울",
                store_type="CAFE",
                status="ACTIVE",
                aircons=[
                    DashboardAircon(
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

    client = build_test_client(FakeSavingsEstimateUsecase(), FakeManualControlUsecase())
    client.app.dependency_overrides[get_dashboard_store_detail_usecase] = lambda: FakeGetStoreDetailUsecase()

    response = client.get("/api/v1/dashboard/stores/store-1")

    assert response.status_code == 200
    aircon = response.json()["data"]["aircons"][0]
    assert aircon["model"] == "AP-2024"
