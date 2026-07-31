"""TG-192 work order usecase 단위 테스트 — fake port로 DB 없이 검증."""

from datetime import date, datetime, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.ports.repositories.store_scope import ANY_STORE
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
    """매장 1개(STORE_ID) 소속 허브, 다른 매장 소속 허브 각 1개.

    ⚠️ 무경계 조회(`store_id=ANY_STORE`)를 **일부러 거부한다.** 매장 경계는 술어로 치는
    것이 계약이라, 유스케이스가 무경계로 읽고 파이썬에서 비교하는 형태로 되돌아가면
    여기서 터진다 — "빠뜨리면 호출 자체가 안 된다"를 fake 가 강제한다. 슬롯이 하나로
    합쳐지면서(`find_hub`/`find_hub_by_id` → `find`) 그 강제가 "메서드가 없다"에서
    "센티널을 거부한다"로 옮겨왔다.
    """

    _HUBS = {HUB_ID: STORE_ID, FOREIGN_HUB_ID: OTHER_STORE_ID}

    def find(self, hub_id, *, store_id):
        assert store_id is not ANY_STORE, "작업서 생성은 경계 안에서만 읽는다"
        owner = self._HUBS.get(hub_id)
        if owner is None or owner != store_id:
            return None
        return _hub(hub_id, owner)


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
        self.close_calls = []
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

    def close(self, work_order_id, *, outcome):
        # 완료·취소가 한 원자로 합쳐졌다 — 유스케이스가 어느 outcome 을 넘겼는지 기록해
        # 두 유스케이스가 같은 값을 넘기는 회귀(취소가 매장을 승격시키는 형태)를 잡는다.
        self.close_calls.append((work_order_id, outcome))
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


def test_create_work_order_foreign_hub_raises_hub_not_found():
    """타 매장 허브는 **이 매장에서 안 보인다** — cross-tenant 404.

    계약 변경(2026-07-31, 정본 전환 #2): 전에는 무경계로 읽고 `hub.store_id != store_id`
    를 비교해 422(WORK_ORDER_DEVICE_NOT_IN_STORE)를 줬다. 경계를 조회 술어로 옮기면
    "없는 허브"와 "타 매장 허브"가 한 답으로 접힌다 — 접히는 것이 목적이다(타 매장 자원의
    존재 여부가 응답으로 새지 않는다). 거절이 사라진 게 아니라 코드가 404 로 바뀐 것이다.
    """
    with pytest.raises(AppException) as exc:
        _create(hub_ids=[FOREIGN_HUB_ID], node_ids=[])
    assert exc.value.error_code.name == "HUB_NOT_FOUND"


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
    "usecase_module,usecase_name,expected_outcome",
    [
        ("complete_work_order_usecase", "CompleteWorkOrderUsecase", WorkOrderStatus.COMPLETED),
        ("cancel_work_order_usecase", "CancelWorkOrderUsecase", WorkOrderStatus.CANCELED),
    ],
)
def test_close_usecase_passes_its_own_outcome(usecase_module, usecase_name, expected_outcome):
    """완료·취소가 한 원자(`close`)로 합쳐진 뒤, 두 유스케이스를 가르는 것은 outcome 하나다.

    이 인자가 뒤집히면 취소가 매장을 ONBOARDING→ACTIVE 로 승격시킨다 — 결과 뷰만 보는
    다른 테스트는 stub 이 같은 값을 돌려주므로 그 뒤집힘을 전부 통과시킨다.
    """
    mod = __import__(f"app.core.application.ops.{usecase_module}", fromlist=[usecase_name])
    repo = FakeWorkOrderRepo()
    repo.close_result = _ok_result()
    work_order_id = uuid4()

    getattr(mod, usecase_name)(repo).execute(work_order_id)

    assert repo.close_calls == [(work_order_id, expected_outcome)]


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
