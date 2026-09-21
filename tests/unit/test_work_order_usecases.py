"""TG-192 work order usecase 단위 테스트 — fake port로 DB 없이 검증."""

from datetime import date, datetime, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.domain.models.ops.work_order import WorkOrder
from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.domain.models.store.store import Store
from app.core.ports.repositories.store_scope import ANY_STORE
from app.core.ports.contracts.work_order import (
    WorkOrderDetailView,
    WorkOrderSummaryView,
)

STORE_ID = uuid4()
OTHER_STORE_ID = uuid4()
HUB_ID = uuid4()
FOREIGN_HUB_ID = uuid4()
NODE_ID = uuid4()
FOREIGN_NODE_ID = uuid4()
UNASSIGNED_NODE_ID = uuid4()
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

    NOTE 무경계 조회(`store_id=ANY_STORE`)를 **일부러 거부한다.** 매장 경계는 술어로 치는
    것이 계약이라, 유스케이스가 무경계로 읽고 파이썬에서 비교하는 형태로 되돌아가면
    여기서 터진다 — "빠뜨리면 호출 자체가 안 된다"를 fake 가 강제한다. 슬롯이 하나로
    합쳐지면서(`find_hub`/`find_hub_by_id` → `find`) 그 강제가 "메서드가 없다"에서
    "센티널을 거부한다"로 옮겨왔다.
    """

    _HUBS = {HUB_ID: STORE_ID, FOREIGN_HUB_ID: OTHER_STORE_ID}

    def find(self, *, store_id, hub_id):
        assert store_id is not ANY_STORE, "작업서 생성은 경계 안에서만 읽는다"
        # `hub_id` 는 포트 시그니처가 UUID(Optional 아님)다 — None 이 오면 그 자체가
        # 호출부(usecase)의 무소속 가드 누락이다. dict.get(None) 이 우연히 None 을
        # 돌려주는 것에 기대면 그 가드를 지워도 이 대역이 계속 초록으로 남는다.
        assert hub_id is not None, "hub_id=None 은 호출부가 조회 전에 걸렀어야 한다"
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
        if node_id == UNASSIGNED_NODE_ID:
            return _node(UNASSIGNED_NODE_ID, None)
        return None


class FakeWorkOrderRepo:
    def __init__(self):
        self.created = []
        # 정본 U 가 다룰 저장분. 대역이 **엔티티를 실제로 들고** 있어야 콜백을 먹일 수
        # 있다 — 인자만 담아 두면 `WorkOrder.complete()`/`cancel()` 의 판정이 대역에서
        # 증발해, 전이 가드를 지워도 이 파일이 초록으로 남는다(2026-08-01 `mark_failed`
        # 대역이 실제로 그 모양이었다).
        self.orders: dict = {}
        self.update_calls = []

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

    def update(self, work_order_id, mutate):
        """정본 U 대역 — **콜백을 엔티티에 실제로 먹인다.**

        `mutate` 를 삼키고 미리 정해 둔 값을 돌려주면 `WorkOrder.complete()` 의
        `WORK_ORDER_ALREADY_CLOSED` 가 이 파일에서 영영 안 걸린다. 부재는 저장소가
        지는 계약이라 여기서 같은 예외를 낸다(`PostgresWorkOrderRepository.update`).
        """
        from app.common.error import OpsErrorCode

        self.update_calls.append(work_order_id)
        order = self.orders.get(work_order_id)
        if order is None:
            raise AppException(OpsErrorCode.WORK_ORDER_NOT_FOUND)
        mutate(order)
        return order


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


def test_create_work_order_foreign_node_raises_node_not_found():
    """타 매장 노드도 **이 매장에서 안 보인다** — 위 허브 형제와 같은 접힘이다.

    계약 변경(2026-08-06, 은수 결정): 전에는 이 자리만 422
    (`WORK_ORDER_DEVICE_NOT_IN_STORE`)였다. 그런데 같은 판정이 어댑터 쓰기 술어에도 있고
    (`postgres_work_order_repository.schedule` 의 `HubRow.store_id == store_id`) 그쪽 답은
    404 라, **같은 요청이 경합 여부에 따라 뒤집혔다** — 응용층 검증과 쓰기 사이에 노드의
    허브가 다른 매장으로 옮겨가면 어댑터가 잡아 404 를 냈다. 두 층을 404 하나로 맞췄다.

    통합 쪽 짝은 `test_w15_cross_store_device_is_refused_by_the_write_predicate` 다 —
    그쪽은 원래부터 404 를 고정하고 있었다.
    """
    with pytest.raises(AppException) as exc:
        _create(hub_ids=[], node_ids=[FOREIGN_NODE_ID])
    assert exc.value.error_code.name == "NODE_NOT_FOUND"


def test_create_work_order_unassigned_node_raises_node_not_found():
    """무소속 노드(hub_id IS NULL)도 NODE_NOT_FOUND — 되물을 허브가 없다.

    `hub_repository.find(hub_id=None)` 이 우연히 0행을 돌려주는 것에 기대지 않고
    유즈케이스가 조회 전에 미리 거른다는 것을 잰다.
    """
    with pytest.raises(AppException) as exc:
        _create(hub_ids=[], node_ids=[UNASSIGNED_NODE_ID])
    assert exc.value.error_code.name == "NODE_NOT_FOUND"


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
    # 식별자를 만드는 것이 팩토리다(uuid7). NOTE `work_orders.id` 엔 DB 기본값이 **없다** —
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
        GetWorkOrderDetailUsecase(FakeWorkOrderRepo()).execute(work_order_id=uuid4())
    assert exc.value.error_code.name == "WORK_ORDER_NOT_FOUND"


# ── 완료 / 취소 ─────────────────────────────────────────────────────────
#
# 구 계약: 저장소 원자 `close(id, outcome=…)` 하나가 전이·매장 승격·재조회를 다 했고,
# 유스케이스는 그 결과 outcome 을 에러코드로 번역만 했다. 지금은 조율이 유스케이스에
# 있고 트랜잭션 경계는 `UnitOfWork` 다 — 그래서 여기 대역은 셋이다(작업서 저장소 ·
# 매장 저장소 · 조회 포트) 그리고 경계 대역 하나.


class FakeUnitOfWork:
    """`with` 한 번 = 트랜잭션 한 번. 중첩 거절과 예외 시 롤백까지 흉내 낸다.

    조율이 경계 **안**에서 일어나는지가 이 판의 핵심이라, 대역이 그것을 잴 수 있어야
    한다. `entered` 로 "블록 안이었나" 를, `committed`/`rolled_back` 으로 "정상 종료였나"
    를 잰다.
    """

    def __init__(self):
        self.depth = 0
        self.entered = 0
        self.committed = 0
        self.rolled_back = 0

    def __enter__(self):
        if self.depth:
            raise RuntimeError("중첩은 허용하지 않는다")
        self.depth += 1
        self.entered += 1
        return self

    def __exit__(self, exc_type, exc, tb):
        self.depth -= 1
        if exc_type is None:
            self.committed += 1
        else:
            self.rolled_back += 1
        return None


class FakeStoreRepo:
    """매장 하나를 엔티티로 들고 있는 대역 — 콜백을 실제로 먹인다.

    `find` 는 잠그지 않고, `update` 는 콜백을 태운 뒤 그 엔티티를 돌려준다(실물
    `PostgresStoreRepository` 와 같은 모양). `update_calls` 로 "승격 대상이 아닐 때
    U 슬롯을 아예 안 부른다"(= `stores.updated_at` 을 안 건드린다)를 잰다.
    """

    def __init__(self, status=StoreStatus.ONBOARDING, *, missing=False):
        self.store = None if missing else _store(status)
        self.find_calls = []
        self.update_calls = []

    def find(self, store_id, *, for_update=False):
        # 잠갔는지도 기록한다 — 승격은 "고칠 셈으로 읽는" 자리라 그것이 계약이다.
        self.find_calls.append((store_id, for_update))
        if self.store is None or self.store.id != store_id:
            return None
        return self.store

    def update(self, store_id, mutate):
        self.update_calls.append(store_id)
        mutate(self.store)
        return self.store


class FakeWorkOrderQueries:
    """상세 투영 대역. 유스케이스가 **UnitOfWork 안에서** 읽는지를 함께 잰다."""

    def __init__(self, uow=None, status="COMPLETED"):
        self._uow = uow
        self._status = status
        self.read_inside_block = []

    def get_work_order_detail(self, work_order_id):
        if self._uow is not None:
            self.read_inside_block.append(self._uow.depth > 0)
        return WorkOrderDetailView(
            id=work_order_id,
            store_id=STORE_ID,
            installer_name="김기사",
            scheduled_date=date(2026, 7, 10),
            status=self._status,
            store_name="매장",
        )

    def list_work_orders(self, status=None, store_id=None, limit=50):  # pragma: no cover
        raise AssertionError("종료 경로는 목록을 안 읽는다")


def _store(status=StoreStatus.ONBOARDING):
    return Store(
        id=STORE_ID,
        name="매장",
        address="",
        region="",
        store_type="cafe",
        status=status,
        created_at=_NOW,
        updated_at=_NOW,
    )


def _scheduled_order(order_id):
    order = WorkOrder.schedule(
        store_id=STORE_ID,
        installer_name="김기사",
        installer_phone=None,
        scheduled_date=date(2026, 7, 10),
        note=None,
        now=_NOW,
    )
    return order.model_copy(update={"id": order_id})


def _complete_usecase(repo, stores, uow, queries, clock=None):
    from app.core.application.ops.complete_work_order_usecase import CompleteWorkOrderUsecase

    kw = {} if clock is None else {"clock": clock}
    return CompleteWorkOrderUsecase(repo, stores, queries, uow, **kw)


def _cancel_usecase(repo, uow, queries, clock=None):
    from app.core.application.ops.cancel_work_order_usecase import CancelWorkOrderUsecase

    kw = {} if clock is None else {"clock": clock}
    return CancelWorkOrderUsecase(repo, queries, uow, **kw)


def _armed(status=StoreStatus.ONBOARDING, *, order_status=None, missing_store=False):
    """작업서 하나가 예약된 채로 세워진 한 벌 — (repo, stores, uow, queries, id)."""
    work_order_id = uuid4()
    repo = FakeWorkOrderRepo()
    order = _scheduled_order(work_order_id)
    if order_status is not None:
        order.status = order_status
    repo.orders[work_order_id] = order
    uow = FakeUnitOfWork()
    stores = FakeStoreRepo(status, missing=missing_store)
    queries = FakeWorkOrderQueries(uow)
    return repo, stores, uow, queries, work_order_id


def test_complete_transitions_the_entity_and_promotes_an_onboarding_store():
    """완료는 **엔티티가** 닫고, 준비 중 매장은 `Store.activate` 로 올라간다.

    전에는 이 둘이 저장소 SQL 이었다 — 작업서는 `.values({"status": target.value, …})`,
    매장은 `values(status="ACTIVE")`. 그래서 `WorkOrder.complete()` 도
    `Store.activate()` 도 프로덕션 호출부가 0이었다.
    """
    repo, stores, uow, queries, work_order_id = _armed()

    result = _complete_usecase(repo, stores, uow, queries).execute(work_order_id=work_order_id)

    assert result.outcome == "OK"
    assert result.store_status == "ACTIVE"
    assert repo.orders[work_order_id].status is WorkOrderStatus.COMPLETED
    assert repo.orders[work_order_id].completed_at is not None
    assert stores.store.status is StoreStatus.ACTIVE
    # 승격은 U 슬롯을 탄다 — 그래야 `stores.updated_at` 이 함께 움직인다.
    assert stores.update_calls == [STORE_ID]


def test_complete_runs_inside_one_unit_of_work_and_reads_the_view_there():
    """전이·승격·투영 읽기가 **한 덩어리** 안이다.

    투영을 블록 밖(커밋 뒤)에서 읽으면 "상태는 바뀌었는데 응답이 500" 경로가 열린다 —
    구 `close` 가 상세를 자기 트랜잭션에서 읽던 이유가 그것이다.
    """
    repo, stores, uow, queries, work_order_id = _armed()

    _complete_usecase(repo, stores, uow, queries).execute(work_order_id=work_order_id)

    assert (uow.entered, uow.committed, uow.rolled_back) == (1, 1, 0)
    assert queries.read_inside_block == [True]


def test_complete_locks_the_store_row_it_reads_to_decide_promotion():
    """승격을 판정하려고 읽는 매장 행은 **잠그고** 읽는다.

    WHY 이 그물이 있는가: 이 읽기와 뒤따르는 U 슬롯의 `FOR UPDATE` 는 **같은 값을 봐야**
    한다. 잠그지 않으면 두 문장 사이에 매장이 중지(INACTIVE)될 수 있고, 그러면 낡은
    판정으로 전이를 태운다 — `Store.can_activate()` 가 INACTIVE 를 허용하므로
    **설치 완료가 중지된 매장을 되살린다.**

    2026-08-06 까지 이 읽기는 잠금이 없었고, 그 창을 막는 것이 `Store.open_first_time`
    의 락 안 재판정뿐이었다(그쪽은 오늘도 그물이 없다 — 이제 도달 불가라 방어로 남는다).
    """
    repo, stores, uow, queries, work_order_id = _armed()

    _complete_usecase(repo, stores, uow, queries).execute(work_order_id=work_order_id)

    assert stores.find_calls == [(stores.store.id, True)]


def test_complete_does_not_promote_a_store_that_is_not_onboarding():
    """이미 ACTIVE 면 조용한 무동작 + 현재 상태 반환(멱등 승격).

    `Store.activate()` 를 그대로 부르면 엔티티가 STORE_STATUS_TRANSITION_FORBIDDEN 을
    올린다 — 그 어긋남을 `Store.is_awaiting_first_open` 이 접는다. U 슬롯을 안 부르는 것도
    계약이다(통짜 UPDATE 라 부르는 것만으로 `updated_at` 이 움직인다).
    """
    repo, stores, uow, queries, work_order_id = _armed(StoreStatus.ACTIVE)

    result = _complete_usecase(repo, stores, uow, queries).execute(work_order_id=work_order_id)

    assert result.store_status == "ACTIVE"
    assert stores.update_calls == []


def test_complete_does_not_promote_an_inactive_store_even_though_the_entity_allows_it():
    """어댑터가 엔티티보다 **좁다** — 그 좁힘이 스펙 결정이라 테스트로 고정한다.

    `Store.can_activate()` 는 INACTIVE 도 허용하지만 설치 완료는 중지된 매장을
    되살리지 않는다. `promote_store` 가 묻는 술어를 `can_activate()` 로 바꾸면 여기가
    빨개진다.
    """
    repo, stores, uow, queries, work_order_id = _armed(StoreStatus.INACTIVE)

    result = _complete_usecase(repo, stores, uow, queries).execute(work_order_id=work_order_id)

    assert result.store_status == "INACTIVE"
    assert stores.store.status is StoreStatus.INACTIVE
    assert stores.update_calls == []


def test_complete_reports_no_store_status_when_the_store_is_gone():
    """매장이 없으면 `store_status` 는 None — 구 `close` 의 `scalar()` 와 같은 답."""
    repo, stores, uow, queries, work_order_id = _armed(missing_store=True)

    result = _complete_usecase(repo, stores, uow, queries).execute(work_order_id=work_order_id)

    assert result.store_status is None


def test_cancel_closes_the_entity_and_never_touches_the_store():
    """취소는 매장을 안 건드린다 — **배선으로** 못박혀 있다.

    `CancelWorkOrderUsecase` 는 `StoreRepository` 를 아예 안 받는다. 전에는 완료·취소가
    같은 원자를 부르고 `outcome` 인자 하나로 갈렸고, 그 인자가 뒤집히면 취소가 매장을
    승격시켰다.
    """
    from app.core.application.ops.cancel_work_order_usecase import CancelWorkOrderUsecase

    repo, _stores, uow, queries, work_order_id = _armed()
    queries._status = "CANCELED"

    result = _cancel_usecase(repo, uow, queries).execute(work_order_id=work_order_id)

    assert result.outcome == "OK"
    assert result.store_status is None
    assert repo.orders[work_order_id].status is WorkOrderStatus.CANCELED
    assert repo.orders[work_order_id].canceled_at is not None
    assert repo.orders[work_order_id].completed_at is None
    parameters = CancelWorkOrderUsecase.__init__.__annotations__
    assert "StoreRepository" not in str(parameters.values())


def test_close_usecases_pass_the_injected_clock_to_the_entity():
    """엔티티가 받는 `now` 는 주입 시계에서 온다 — 저장은 안 된다(§6 (c), 실 DB 가 잰다)."""
    fixed = datetime(2026, 8, 2, 3, 4, 5, tzinfo=timezone.utc)

    repo, stores, uow, queries, work_order_id = _armed()
    _complete_usecase(repo, stores, uow, queries, clock=lambda: fixed).execute(work_order_id=work_order_id)
    assert repo.orders[work_order_id].completed_at == fixed
    assert stores.store.updated_at == fixed

    repo, _stores, uow, queries, work_order_id = _armed()
    _cancel_usecase(repo, uow, queries, clock=lambda: fixed).execute(work_order_id=work_order_id)
    assert repo.orders[work_order_id].canceled_at == fixed


@pytest.mark.parametrize("kind", ["complete", "cancel"])
def test_close_usecase_not_found_raises_404_and_rolls_back(kind):
    repo, stores, uow, queries, _ = _armed()

    usecase = (
        _complete_usecase(repo, stores, uow, queries)
        if kind == "complete"
        else _cancel_usecase(repo, uow, queries)
    )
    with pytest.raises(AppException) as exc:
        usecase.execute(work_order_id=uuid4())

    assert exc.value.error_code.name == "WORK_ORDER_NOT_FOUND"
    assert (uow.committed, uow.rolled_back) == (0, 1)


@pytest.mark.parametrize("kind", ["complete", "cancel"])
def test_close_usecase_already_closed_raises_409_and_rolls_back(kind):
    """이미 닫힌 작업서 → 409. 그 판정은 **엔티티**가 진다.

    `WorkOrder.complete()`/`cancel()` 의 가드를 지우면 여기가 빨개진다 — 대역이 콜백을
    엔티티에 실제로 먹이기 때문이다(엔티티 단위테스트만 빨개지는 상태가 아니다).
    """
    repo, stores, uow, queries, work_order_id = _armed(order_status=WorkOrderStatus.COMPLETED)

    usecase = (
        _complete_usecase(repo, stores, uow, queries)
        if kind == "complete"
        else _cancel_usecase(repo, uow, queries)
    )
    with pytest.raises(AppException) as exc:
        usecase.execute(work_order_id=work_order_id)

    assert exc.value.error_code.name == "WORK_ORDER_ALREADY_CLOSED"
    assert (uow.committed, uow.rolled_back) == (0, 1)
    # 매장은 안 올라갔다 — 작업서가 안 닫혔으면 승격도 없다.
    assert stores.update_calls == []
