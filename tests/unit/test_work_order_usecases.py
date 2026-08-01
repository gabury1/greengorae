"""TG-192 work order usecase 단위 테스트 — fake port로 DB 없이 검증."""

from datetime import date, datetime, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.domain.models.ops.work_order import WorkOrder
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


class FakeStoreQueries:
    """STORE_ID·OTHER_STORE_ID 두 매장만 존재한다.

    존재 판정은 정본이 아니라 조회 포트(`StoreQueries.exists`)다 — 이 유스케이스가
    매장을 부르는 목적이 "FK 위반 500 대신 404" 하나뿐이라, 엔티티를 세우면 재구성
    실패라는 새 실패 모드가 붙는다.
    """

    def exists(self, store_id):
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

    def find(self, node_id):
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

    def schedule(self, order, hub_ids, node_ids):
        # 포트가 엔티티를 받는다 — 스칼라를 받으면 `WorkOrder.schedule` 의 호출부가
        # 다시 0이 되고, 이름 trim·길이 상한·초기 상태·id 의 정본이 usecase 로 흩어진다.
        # 엔티티 자체를 담아 두어 아래 테스트들이 무엇이 왔는지 직접 잰다.
        self.created.append((order, hub_ids, node_ids))
        return WorkOrderDetailView(
            id=order.id,
            store_id=order.store_id,
            installer_name=order.installer_name,
            installer_phone=order.installer_phone,
            scheduled_date=order.scheduled_date,
            status=order.status.value,
            note=order.note,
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


def _create(repo=None, clock=None, **overrides):
    from app.core.application.ops.create_work_order_usecase import CreateWorkOrderUsecase

    # clock 은 생성자 주입이다(규약 §7 — `utc_now` 를 monkeypatch 하지 않는다).
    kw = {} if clock is None else {"clock": clock}
    usecase = CreateWorkOrderUsecase(
        repo or FakeWorkOrderRepo(), FakeHubRepo(), FakeNodeRepo(), FakeStoreQueries(), **kw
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
    assert repo.created[0][1] == [HUB_ID]
    assert repo.created[0][2] == [NODE_ID]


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
    assert repo.created[0][1] == [HUB_ID]
    assert repo.created[0][2] == [NODE_ID]


# ── 생성이 엔티티를 탄다 (2026-08-01) ───────────────────────────────────


def test_create_work_order_passes_an_entity_built_by_schedule():
    """저장소가 받는 것은 스칼라가 아니라 `WorkOrder.schedule` 이 세운 엔티티다.

    스칼라를 넘기면 그 팩토리의 프로덕션 호출부가 0이 되고, 이름 trim·세 길이 상한·
    "예약 상태로 태어난다"·`id` 생성 규칙이 엔티티 docstring · 채널 DTO · SQL 세 곳에
    복제된 채 정본만 안 불린다(2026-08-01 device 에서 실증된 병).
    """
    repo = FakeWorkOrderRepo()
    _create(repo, installer_name="  김기사  ", installer_phone="010-1", note="메모")

    order, hub_ids, node_ids = repo.created[0]
    assert isinstance(order, WorkOrder)
    assert order.installer_name == "김기사"  # 팩토리가 trim 한 값 그대로
    assert order.store_id == STORE_ID
    assert order.status is WorkOrderStatus.SCHEDULED
    # 식별자를 만드는 것이 팩토리다(uuid7). ⚠️ `work_orders.id` 엔 DB 기본값이 **없다** —
    # Hub/Node 처럼 `gen_random_uuid()` 와 경쟁하던 자리가 아니라, 전에는 **어댑터가
    # 따로 `uuid7()` 을 부르던** 자리다(그래서 엔티티 id 와 저장 id 가 같다는 보장이 계약에
    # 없었다). 저장 쪽이 엔티티 것을 쓰는지는 실 DB 가 잰다(integration `test_w16_…`).
    assert order.id.version == 7
    assert order.installer_phone == "010-1"
    assert order.note == "메모"
    # 장치 목록은 엔티티 밖으로 남는다 — 저장 시 경계 술어가 SQL 에 있어야 하기 때문.
    assert not hasattr(order, "hub_ids")
    assert (hub_ids, node_ids) == ([HUB_ID], [NODE_ID])


def test_create_work_order_entity_timestamps_come_from_the_injected_clock():
    """엔티티의 `created_at`/`updated_at` 은 주입 시계에서 온다 — **그러나 저장은 안 된다.**

    이 비대칭이 clock 규약 §6 판정 (b)다: `work_orders.created_at` 은 목록 정렬 키라
    (`order_by(scheduled_date asc, created_at asc)`) DB 시계가 종착지다. 저장소가 이
    값을 `.values()` 에 넣지 않는지는 실 DB 쪽이 잰다
    (`tests/integration/test_work_order_repository_db.py::test_w16_…`).
    """
    repo = FakeWorkOrderRepo()
    fixed = datetime(2026, 8, 1, 3, 4, 5, tzinfo=timezone.utc)
    _create(repo, clock=lambda: fixed)

    order = repo.created[0][0]
    assert order.created_at == fixed
    assert order.updated_at == fixed


def test_create_work_order_blank_installer_name_rejected_by_the_entity():
    """DTO 를 안 거친 호출자에게도 거절이 있다 — 전에는 DB CHECK 위반(500)이었다.

    wire 경로는 `CreateWorkOrderRequest` 가 먼저 422 로 막으므로 여기서 계약이
    바뀌지 않는다. 바뀐 것은 DTO 밖 호출자의 실패 모드다.
    """
    with pytest.raises(AppException) as exc:
        _create(installer_name="   ")
    assert exc.value.error_code.name == "WORK_ORDER_FIELD_INVALID"


def test_create_work_order_validates_the_entity_after_the_device_checks():
    """엔티티 조립은 장치 검증 **뒤**다 — 에러 코드 순서를 리팩터가 바꾸면 안 된다.

    앞으로 당기면 "없는 매장 + 빈 이름" 요청의 답이 STORE_NOT_FOUND 에서
    WORK_ORDER_FIELD_INVALID 로 조용히 바뀐다.
    """
    with pytest.raises(AppException) as exc:
        _create(store_id=uuid4(), installer_name="   ")
    assert exc.value.error_code.name == "STORE_NOT_FOUND"

    with pytest.raises(AppException) as exc:
        _create(hub_ids=[FOREIGN_HUB_ID], node_ids=[], installer_name="   ")
    assert exc.value.error_code.name == "HUB_NOT_FOUND"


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
