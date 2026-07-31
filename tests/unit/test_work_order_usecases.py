"""TG-192 work order usecase 단위 테스트 — fake port로 DB 없이 검증."""

from datetime import date, datetime, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.ports.contracts.work_order import (
    WorkOrderCloseResultView,
    WorkOrderDetailView,
    WorkOrderSummaryView,
)

STORE_ID = uuid4()
OTHER_STORE_ID = uuid4()
HUB_ID = uuid4()
FOREIGN_HUB_ID = uuid4()
NODE_ID = uuid4()
FOREIGN_NODE_ID = uuid4()
_NOW = datetime(2026, 7, 6, tzinfo=timezone.utc)


def _hub(hub_id, store_id):
    return Hub(
        id=hub_id,
        store_id=store_id,
        name="hub",
        mac_address="AA:BB:CC:DD:EE:01",
        created_at=_NOW,
        updated_at=_NOW,
    )


def _node(node_id, hub_id):
    return Node(
        id=node_id,
        hub_id=hub_id,
        mac_address="AA:BB:CC:DD:EE:02",
        node_type="SENSOR_NODE",
        firmware_version="1.0.0",
        created_at=_NOW,
        updated_at=_NOW,
    )


class FakeStoreRepo:
    """STORE_ID·OTHER_STORE_ID 두 매장만 존재한다."""

    def store_exists(self, store_id):
        return store_id in (STORE_ID, OTHER_STORE_ID)


class FakeHubRepo:
    """매장 1개(STORE_ID) 소속 허브, 다른 매장 소속 허브 각 1개."""

    def find_hub_by_id(self, hub_id):
        if hub_id == HUB_ID:
            return _hub(HUB_ID, STORE_ID)
        if hub_id == FOREIGN_HUB_ID:
            return _hub(FOREIGN_HUB_ID, OTHER_STORE_ID)
        return None


class FakeNodeRepo:
    """매장 1개(STORE_ID) 소속 노드, 다른 매장 소속 노드 각 1개."""

    def find_node(self, node_id):
        if node_id == NODE_ID:
            return _node(NODE_ID, HUB_ID)
        if node_id == FOREIGN_NODE_ID:
            return _node(FOREIGN_NODE_ID, FOREIGN_HUB_ID)
        return None


class FakeWorkOrderRepo:
    def __init__(self):
        self.created = []
        self.close_result = WorkOrderCloseResultView(outcome="NOT_FOUND")

    def create_work_order(
        self,
        store_id,
        installer_name,
        installer_phone,
        scheduled_date,
        note,
        hub_ids,
        node_ids,
    ):
        self.created.append((store_id, installer_name, hub_ids, node_ids))
        return WorkOrderDetailView(
            id=uuid4(),
            store_id=store_id,
            installer_name=installer_name,
            installer_phone=installer_phone,
            scheduled_date=scheduled_date,
            note=note,
            store_name="매장",
        )

    def list_work_orders(self, status=None, store_id=None, limit=50):
        self.list_args = (status, store_id, limit)
        return [
            WorkOrderSummaryView(
                id=uuid4(),
                store_id=STORE_ID,
                installer_name="기사",
                scheduled_date=date(2026, 7, 10),
                store_name="매장",
                device_count=2,
            )
        ]

    def get_work_order_detail(self, work_order_id):
        return None

    def complete_work_order(self, work_order_id):
        return self.close_result

    def cancel_work_order(self, work_order_id):
        return self.close_result


def _create(repo=None, **overrides):
    from app.core.application.ops.create_work_order_usecase import CreateWorkOrderUsecase

    usecase = CreateWorkOrderUsecase(
        repo or FakeWorkOrderRepo(), FakeHubRepo(), FakeNodeRepo(), FakeStoreRepo()
    )
    kwargs = dict(
        store_id=STORE_ID,
        installer_name="김기사",
        installer_phone=None,
        scheduled_date=date(2026, 7, 10),
        note=None,
        hub_ids=[HUB_ID],
        node_ids=[NODE_ID],
    )
    kwargs.update(overrides)
    return usecase.execute(**kwargs)


# ── 생성 ────────────────────────────────────────────────────────────────


def test_create_work_order_happy_path():
    repo = FakeWorkOrderRepo()
    result = _create(repo)
    assert result.installer_name == "김기사"
    assert repo.created[0][2] == [HUB_ID]
    assert repo.created[0][3] == [NODE_ID]


def test_create_work_order_unknown_store_raises_store_not_found():
    with pytest.raises(AppException) as exc:
        _create(store_id=uuid4())
    assert exc.value.error_code.name == "STORE_NOT_FOUND"


def test_create_work_order_empty_devices_raises_422():
    with pytest.raises(AppException) as exc:
        _create(hub_ids=[], node_ids=[])
    assert exc.value.error_code.name == "WORK_ORDER_EMPTY_DEVICES"


def test_create_work_order_missing_hub_raises_hub_not_found():
    with pytest.raises(AppException) as exc:
        _create(hub_ids=[uuid4()], node_ids=[])
    assert exc.value.error_code.name == "HUB_NOT_FOUND"


def test_create_work_order_missing_node_raises_node_not_found():
    with pytest.raises(AppException) as exc:
        _create(hub_ids=[], node_ids=[uuid4()])
    assert exc.value.error_code.name == "NODE_NOT_FOUND"


def test_create_work_order_foreign_hub_raises_not_in_store():
    with pytest.raises(AppException) as exc:
        _create(hub_ids=[FOREIGN_HUB_ID], node_ids=[])
    assert exc.value.error_code.name == "WORK_ORDER_DEVICE_NOT_IN_STORE"


def test_create_work_order_foreign_node_raises_not_in_store():
    with pytest.raises(AppException) as exc:
        _create(hub_ids=[], node_ids=[FOREIGN_NODE_ID])
    assert exc.value.error_code.name == "WORK_ORDER_DEVICE_NOT_IN_STORE"


def test_create_work_order_duplicate_device_ids_deduped():
    repo = FakeWorkOrderRepo()
    _create(repo, hub_ids=[HUB_ID, HUB_ID], node_ids=[NODE_ID, NODE_ID])
    assert repo.created[0][2] == [HUB_ID]
    assert repo.created[0][3] == [NODE_ID]


# ── 목록 / 상세 ─────────────────────────────────────────────────────────


def test_list_work_orders_passes_filters():
    from app.core.application.ops.list_work_orders_usecase import ListWorkOrdersUsecase

    repo = FakeWorkOrderRepo()
    result = ListWorkOrdersUsecase(repo).execute(
        status="SCHEDULED",
        store_id=STORE_ID,
        limit=10,
    )
    assert result[0].device_count == 2
    assert repo.list_args == ("SCHEDULED", STORE_ID, 10)


def test_get_work_order_detail_not_found_raises_404():
    from app.core.application.ops.get_work_order_detail_usecase import GetWorkOrderDetailUsecase

    with pytest.raises(AppException) as exc:
        GetWorkOrderDetailUsecase(FakeWorkOrderRepo()).execute(uuid4())
    assert exc.value.error_code.name == "WORK_ORDER_NOT_FOUND"


# ── 완료 / 취소 ─────────────────────────────────────────────────────────


def _ok_result(status="COMPLETED"):
    return WorkOrderCloseResultView(
        outcome="OK",
        work_order=WorkOrderDetailView(
            id=uuid4(),
            store_id=STORE_ID,
            installer_name="김기사",
            scheduled_date=date(2026, 7, 10),
            status=status,
            store_name="매장",
        ),
        store_status="ACTIVE" if status == "COMPLETED" else None,
    )


@pytest.mark.parametrize(
    "usecase_module,usecase_name",
    [
        ("complete_work_order_usecase", "CompleteWorkOrderUsecase"),
        ("cancel_work_order_usecase", "CancelWorkOrderUsecase"),
    ],
)
def test_close_usecase_ok_returns_result(usecase_module, usecase_name):
    mod = __import__(f"app.core.application.ops.{usecase_module}", fromlist=[usecase_name])
    repo = FakeWorkOrderRepo()
    repo.close_result = _ok_result()
    result = getattr(mod, usecase_name)(repo).execute(uuid4())
    assert result.outcome == "OK"


@pytest.mark.parametrize(
    "usecase_module,usecase_name",
    [
        ("complete_work_order_usecase", "CompleteWorkOrderUsecase"),
        ("cancel_work_order_usecase", "CancelWorkOrderUsecase"),
    ],
)
def test_close_usecase_not_found_raises_404(usecase_module, usecase_name):
    mod = __import__(f"app.core.application.ops.{usecase_module}", fromlist=[usecase_name])
    repo = FakeWorkOrderRepo()
    repo.close_result = WorkOrderCloseResultView(outcome="NOT_FOUND")
    with pytest.raises(AppException) as exc:
        getattr(mod, usecase_name)(repo).execute(uuid4())
    assert exc.value.error_code.name == "WORK_ORDER_NOT_FOUND"


@pytest.mark.parametrize(
    "usecase_module,usecase_name",
    [
        ("complete_work_order_usecase", "CompleteWorkOrderUsecase"),
        ("cancel_work_order_usecase", "CancelWorkOrderUsecase"),
    ],
)
def test_close_usecase_already_closed_raises_409(usecase_module, usecase_name):
    mod = __import__(f"app.core.application.ops.{usecase_module}", fromlist=[usecase_name])
    repo = FakeWorkOrderRepo()
    repo.close_result = WorkOrderCloseResultView(outcome="ALREADY_CLOSED")
    with pytest.raises(AppException) as exc:
        getattr(mod, usecase_name)(repo).execute(uuid4())
    assert exc.value.error_code.name == "WORK_ORDER_ALREADY_CLOSED"
