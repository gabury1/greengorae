"""TG-192 work order 라우터 단위 테스트 — fake usecase 주입."""

from datetime import date
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import (
    get_cancel_work_order_usecase,
    get_complete_work_order_usecase,
    get_create_work_order_usecase,
    get_dashboard_admin_session,
    get_list_work_orders_usecase,
    get_work_order_detail_usecase,
)
from app.common.error import AppException, OpsErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.ops.list_work_orders_usecase import WorkOrderSummaryResult
from app.core.application.ops.result.work_order_close_result import WorkOrderCloseResult
from app.core.application.ops.result.work_order_detail_result import WorkOrderDetailResult
from app.core.ports.contracts.work_order import (
    WorkOrderDetailView,
    WorkOrderSummaryView,
)
from app.core.ports.external.dashboard_auth import DashboardSession

STORE_ID = uuid4()
WO_ID = uuid4()


class FakeCreateUsecase:
    def __init__(self):
        self.calls = []

    def execute(
        self,
        store_id,
        installer_name,
        installer_phone,
        scheduled_date,
        note,
        hub_ids,
        node_ids,
    ):
        kwargs = {
            "store_id": store_id,
            "installer_name": installer_name,
            "installer_phone": installer_phone,
            "scheduled_date": scheduled_date,
            "note": note,
            "hub_ids": hub_ids,
            "node_ids": node_ids,
        }
        self.calls.append(kwargs)
        return WorkOrderDetailResult.of(
            WorkOrderDetailView(
                id=WO_ID,
                store_id=store_id,
                installer_name=installer_name,
                scheduled_date=scheduled_date,
                store_name="매장",
            )
        )


class FakeListUsecase:
    def __init__(self):
        self.calls = []

    def execute(self, status, store_id, limit):
        self.calls.append((status, store_id, limit))
        return [
            WorkOrderSummaryResult.of(
                WorkOrderSummaryView(
                    id=WO_ID,
                    store_id=STORE_ID,
                    installer_name="김기사",
                    scheduled_date=date(2026, 7, 10),
                    store_name="매장",
                    device_count=3,
                )
            )
        ]


class FakeDetailUsecase:
    def execute(self, work_order_id):
        return WorkOrderDetailResult.of(
            WorkOrderDetailView(
                id=work_order_id,
                store_id=STORE_ID,
                installer_name="김기사",
                scheduled_date=date(2026, 7, 10),
                store_name="매장",
                devices=[],
            )
        )


class FakeCloseUsecase:
    """complete/cancel 공용 fake — 지정한 결과 또는 예외를 낸다."""

    def __init__(self, result=None, error_code=None):
        self._result = result
        self._error_code = error_code
        self.calls = []

    def execute(self, work_order_id):
        self.calls.append(work_order_id)
        if self._error_code is not None:
            raise AppException(self._error_code)
        return self._result


def _closed_result(status: str) -> WorkOrderCloseResult:
    return WorkOrderCloseResult(
        outcome="OK",
        work_order=WorkOrderDetailResult.of(
            WorkOrderDetailView(
                id=WO_ID,
                store_id=STORE_ID,
                installer_name="김기사",
                scheduled_date=date(2026, 7, 10),
                status=status,
                store_name="매장",
            )
        ),
        store_status="ACTIVE" if status == "COMPLETED" else None,
    )


def build_client(
    create=None,
    lister=None,
    detail=None,
    complete=None,
    cancel=None,
) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardSession(
        member_id="member-1",
        email="admin@example.com",
        is_platform_admin=True,
    )
    app.dependency_overrides[get_create_work_order_usecase] = lambda: create or FakeCreateUsecase()
    app.dependency_overrides[get_list_work_orders_usecase] = lambda: lister or FakeListUsecase()
    app.dependency_overrides[get_work_order_detail_usecase] = lambda: detail or FakeDetailUsecase()
    app.dependency_overrides[get_complete_work_order_usecase] = lambda: (
        complete or FakeCloseUsecase(_closed_result("COMPLETED"))
    )
    app.dependency_overrides[get_cancel_work_order_usecase] = lambda: (
        cancel or FakeCloseUsecase(_closed_result("CANCELED"))
    )
    return TestClient(app)


# ── 생성 ────────────────────────────────────────────────────────────────


def test_create_work_order_returns_envelope():
    create = FakeCreateUsecase()
    client = build_client(create=create)
    resp = client.post(
        f"/api/v1/dashboard/stores/{STORE_ID}/work-orders",
        json={
            "installer_name": "  김기사  ",
            "scheduled_date": "2026-07-10",
            "hub_ids": [str(uuid4())],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == 200
    assert body["data"]["installer_name"] == "김기사"
    assert create.calls[0]["store_id"] == STORE_ID
    assert create.calls[0]["installer_name"] == "김기사"  # strip 적용
    assert create.calls[0]["node_ids"] == []  # 생략 시 빈 목록


def test_create_work_order_missing_installer_name_422():
    resp = build_client().post(
        f"/api/v1/dashboard/stores/{STORE_ID}/work-orders",
        json={"scheduled_date": "2026-07-10", "hub_ids": []},
    )
    assert resp.status_code == 422


def test_create_work_order_too_many_devices_422():
    resp = build_client().post(
        f"/api/v1/dashboard/stores/{STORE_ID}/work-orders",
        json={
            "installer_name": "김기사",
            "scheduled_date": "2026-07-10",
            "hub_ids": [str(uuid4()) for _ in range(201)],
        },
    )
    assert resp.status_code == 422


def test_create_work_order_blank_installer_name_422():
    resp = build_client().post(
        f"/api/v1/dashboard/stores/{STORE_ID}/work-orders",
        json={"installer_name": "   ", "scheduled_date": "2026-07-10", "hub_ids": [str(uuid4())]},
    )
    assert resp.status_code == 422


# ── 목록 / 상세 ─────────────────────────────────────────────────────────


def test_list_work_orders_returns_items_and_passes_filters():
    lister = FakeListUsecase()
    resp = build_client(lister=lister).get(
        f"/api/v1/dashboard/work-orders?status=SCHEDULED&store_id={STORE_ID}&limit=10"
    )
    assert resp.status_code == 200
    assert resp.json()["data"][0]["device_count"] == 3
    assert lister.calls[0] == ("SCHEDULED", STORE_ID, 10)


def test_list_work_orders_invalid_status_422():
    resp = build_client().get("/api/v1/dashboard/work-orders?status=WRONG")
    assert resp.status_code == 422


def test_get_work_order_detail_returns_devices():
    resp = build_client().get(f"/api/v1/dashboard/work-orders/{WO_ID}")
    assert resp.status_code == 200
    assert resp.json()["data"]["devices"] == []


# ── 완료 / 취소 ─────────────────────────────────────────────────────────


def test_complete_work_order_returns_store_status():
    complete = FakeCloseUsecase(_closed_result("COMPLETED"))
    resp = build_client(complete=complete).post(f"/api/v1/dashboard/work-orders/{WO_ID}/complete")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["work_order"]["status"] == "COMPLETED"
    assert data["store_status"] == "ACTIVE"
    assert complete.calls == [WO_ID]


def test_complete_work_order_already_closed_409():
    complete = FakeCloseUsecase(error_code=OpsErrorCode.WORK_ORDER_ALREADY_CLOSED)
    resp = build_client(complete=complete).post(f"/api/v1/dashboard/work-orders/{WO_ID}/complete")
    assert resp.status_code == 409


def test_cancel_work_order_returns_canceled():
    resp = build_client().post(f"/api/v1/dashboard/work-orders/{WO_ID}/cancel")
    assert resp.status_code == 200
    assert resp.json()["data"]["work_order"]["status"] == "CANCELED"


def test_cancel_work_order_not_found_404():
    cancel = FakeCloseUsecase(error_code=OpsErrorCode.WORK_ORDER_NOT_FOUND)
    resp = build_client(cancel=cancel).post(f"/api/v1/dashboard/work-orders/{WO_ID}/cancel")
    assert resp.status_code == 404
