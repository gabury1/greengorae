"""TG-192 통합 테스트 — PostgresWorkOrderRepository.

로컬 Postgres(compose)가 떠 있고 work_orders 테이블이 있을 때만 실행 — 아니면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

시나리오 (Phase A):
  W1  create → detail 왕복 — 허브 1 + 노드 1, store_name/MAC 스냅샷/디바이스 kind 확인
  W2  list — status/store_id 필터 + device_count
  W3  없는 id 상세 → None
  W4  장치 삭제 후에도 detail에 스냅샷(mac) 유지, live 필드는 None (FK SET NULL)

NOTE **W5~W12 는 어댑터가 아니라 유스케이스를 친다(2026-08-02).** 종료가 저장소 원자
(`close`)에서 `UnitOfWork` + 정본 U + 매장 U 조합으로 접혔고, 매장 승격은 이제 어댑터를
직접 불러서는 아예 안 타는 경로다. `_Closers` 가 그 조립을 한 자리에 모은다.

시나리오 (Phase B — complete/cancel, 단일 트랜잭션):
  W5  complete: SCHEDULED + 매장 ONBOARDING → COMPLETED + completed_at + 매장 ACTIVE
  W6  멱등 승격: 매장 이미 ACTIVE → outcome OK, 매장 그대로 ACTIVE
  W7  재완료 → ALREADY_CLOSED (완료 시각·매장 상태 불변)
  W8  미존재 id → NOT_FOUND
  W9  cancel: CANCELED + canceled_at, 매장 상태 불변(ONBOARDING 유지)
  W10 매장 INACTIVE → 완료는 기록되고 매장은 INACTIVE 그대로 (승격 안 함)
  W11 동시 complete vs cancel — FOR UPDATE 직렬화로 정확히 하나만 OK

시나리오 (O0-2 / I-2 — INSERT…SELECT 롤백 분기, adapter :91·:106):
  W13 없는 hub_id 직접 전달 → SELECT 0행 → rowcount==0 → HUB_NOT_FOUND + work_orders 롤백
  W14 없는 node_id 직접 전달 → SELECT 0행 → rowcount==0 → NODE_NOT_FOUND + work_orders 롤백
  W15 타 매장 장치 직접 전달 → 쓰기 SELECT 의 매장 술어가 0행으로 거절 + 롤백

시나리오 (2026-08-01 — 생성 슬롯이 엔티티를 받는다):
  W16 엔티티가 정하는 것(id·trim 이름·status)은 저장되고, 들고 온 시각 둘은 무시된다
      (`created_at`/`updated_at` 은 DB 시계 — clock 규약 §6 판정 (b), 목록 정렬 키)

시나리오 (2026-08-02 — 종료가 정본 U + UnitOfWork 로 접혔다):
  W19 승격이 일어나면 `stores.updated_at` 도 움직인다 — 승격이 없으면 안 움직인다
      (구 `values(status="ACTIVE")` 한 컬럼 쓰기의 결함)
  W20 종료 시각은 여전히 DB 시계 — 유스케이스에 먼 과거 시계를 주입해도 안 저장된다

시나리오 (2026-08-02 검수 #12 — 트랜잭션 경계를 실제로 재는 자리):
  W22 승격이 터지면 작업서 전이도 롤백된다. **W5~W21 은 이걸 못 잡는다** — 그쪽은 전부
      성공 경로라 커밋 경계가 있든 없든 결과가 같다. 원자성은 실패 경로에서만 보인다.
"""

from __future__ import annotations

import threading
from datetime import date, datetime, timedelta, timezone
from functools import partial
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from app.common.error import AppException, DeviceErrorCode, OpsErrorCode, StoreErrorCode
from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.domain.models.ops.work_order import WorkOrder
from app.core.application.ops.result.work_order_close_result import WorkOrderCloseResult
from tests.integration.conftest import make_integration_engine, purge_devices, seed_devices


from tests.integration.conftest import DB_URL

# 엔티티가 들고 오는 시각 — **일부러 먼 과거**로 둔다. 저장소가 이 값을 `.values()` 에
# 이으면 `work_orders.created_at` 이 2020년으로 찍혀 W16 이 빨개진다.
_ENTITY_NOW = datetime(2020, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


def _make_engine():
    return make_integration_engine(DB_URL, required_tables={"work_orders": "마이그레이션 미적용"})


@pytest.fixture(scope="module")
def engine():
    return _make_engine()


@pytest.fixture()
def store_fixture(engine):
    """매장 + 허브 + (허브 소속) 노드 한 벌. 테스트 후 전부 삭제."""
    store_id, hub_id, node_id = uuid4(), uuid4(), uuid4()
    suffix = str(uuid4())[:8]
    hub_mac = f"AA:19:20:{suffix[:2]}:{suffix[2:4]}:{suffix[4:6]}".upper()
    node_mac = f"BB:19:20:{suffix[:2]}:{suffix[2:4]}:{suffix[4:6]}".upper()
    with engine.begin() as conn:
        # 물건이 먼저다 — 대장(`devices`)에 없는 MAC 은 배치 줄을 못 만든다(20260813_0001).
        seed_devices(conn, (hub_mac, "HUB"), (node_mac, "SENSOR_NODE"))
        conn.execute(
            text(
                """
                INSERT INTO stores (id, name, address, region, store_type)
                VALUES (:sid, :name, '', '', 'cafe')
                """
            ),
            {"sid": str(store_id), "name": f"TG192 통합테스트 매장 {suffix}"},
        )
        conn.execute(
            text(
                """
                INSERT INTO hubs (id, store_id, name, mac_address, firmware_version)
                VALUES (:hid, :sid, 'tg192-hub', :mac, '1.0.0')
                """
            ),
            {"hid": str(hub_id), "sid": str(store_id), "mac": hub_mac},
        )
        conn.execute(
            text(
                """
                INSERT INTO nodes (id, hub_id, name, mac_address, node_type, firmware_version)
                VALUES (:nid, :hid, 'tg192-node', :mac, 'SENSOR_NODE', '1.0.0')
                """
            ),
            {"nid": str(node_id), "hid": str(hub_id), "mac": node_mac},
        )
    yield {
        "store_id": store_id,
        "hub_id": hub_id,
        "node_id": node_id,
        "name": f"TG192 통합테스트 매장 {suffix}",
    }
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM work_orders WHERE store_id = :sid"), {"sid": str(store_id)})
        conn.execute(text("DELETE FROM nodes WHERE id = :nid"), {"nid": str(node_id)})
        conn.execute(text("DELETE FROM hubs WHERE id = :hid"), {"hid": str(hub_id)})
        # 배치 줄을 지운 뒤 대장 줄 — FK 방향이 그렇다.
        purge_devices(conn, hub_mac, node_mac)
        conn.execute(text("DELETE FROM stores WHERE id = :sid"), {"sid": str(store_id)})


def _repo(engine):
    from sqlalchemy.orm import sessionmaker

    from app.core.adapters.outbound.persistence.repositories.postgres_work_order_repository import (
        PostgresWorkOrderRepository,
    )

    return PostgresWorkOrderRepository(sessionmaker(engine))


def _queries(engine):
    """조회 구현(`PostgresWorkOrderQueries`) — 정본과 같은 session_factory 하나만 받는다.

    목록·상세 투영은 정본 저장소에서 이쪽으로 옮겨갔다(파일 단위 독립성 계약).
    """
    from sqlalchemy.orm import sessionmaker

    from app.core.adapters.outbound.persistence.queries.postgres_work_order_queries import (
        PostgresWorkOrderQueries,
    )

    return PostgresWorkOrderQueries(sessionmaker(engine))


class _Closers:
    """완료·취소 유스케이스 한 벌 — 실물 저장소 · 조회 · `UnitOfWork` 로 조립한다.

    NOTE **이 파일의 W5~W12 는 이제 어댑터가 아니라 유스케이스를 친다.** 구 계약에서는
    종료가 저장소 원자(`close`) 하나였지만, 지금은 조율이 유스케이스에 있고 트랜잭션
    경계가 `UnitOfWork` 다 — 어댑터만 부르면 매장 승격 경로가 **아무 테스트도 안 태우는**
    상태가 된다. 시나리오 이름과 검증 내용은 그대로 두고 부르는 문장만 옮겼다.

    같은 `sessionmaker` 를 넷이 공유한다(저장소 둘 · 조회 · UoW). 안 그러면 저장소가
    주변 세션에 합류하지 못하고 각자 자기 트랜잭션을 연다.
    """

    def __init__(self, engine, clock=None):
        from sqlalchemy.orm import sessionmaker

        from app.core.adapters.outbound.persistence.repositories.postgres_store_repository import (
            PostgresStoreRepository,
        )
        from app.core.adapters.outbound.persistence.queries.postgres_work_order_queries import (
            PostgresWorkOrderQueries,
        )
        from app.core.adapters.outbound.persistence.repositories.postgres_work_order_repository import (
            PostgresWorkOrderRepository,
        )
        from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import (
            SqlAlchemyUnitOfWork,
        )
        from app.core.application.ops.cancel_work_order_usecase import CancelWorkOrderUsecase
        from app.core.application.ops.complete_work_order_usecase import CompleteWorkOrderUsecase

        session_factory = sessionmaker(engine)
        work_orders = PostgresWorkOrderRepository(session_factory)
        stores = PostgresStoreRepository(session_factory)
        queries = PostgresWorkOrderQueries(session_factory)
        uow = SqlAlchemyUnitOfWork(session_factory)
        kw = {} if clock is None else {"clock": clock}
        self.complete = CompleteWorkOrderUsecase(work_orders, stores, queries, uow, **kw)
        self.cancel = CancelWorkOrderUsecase(work_orders, queries, uow, **kw)


# 구 `close` 의 outcome 반환을 이 파일의 시나리오 어휘로 되접는다. 유스케이스는 실패를
# **예외**로 낸다(저장소가 문자열을 돌려주면 유스케이스가 곧바로 같은 코드의 예외로
# 바꾸던 왕복을 걷었다) — 그 코드가 곧 outcome 이다.
_OUTCOME_BY_CODE = {
    OpsErrorCode.WORK_ORDER_NOT_FOUND: "NOT_FOUND",
    OpsErrorCode.WORK_ORDER_ALREADY_CLOSED: "ALREADY_CLOSED",
}


def _run_close(usecase, work_order_id):
    try:
        return usecase.execute(work_order_id=work_order_id)
    except AppException as exc:
        # 실패 갈래는 예외로 나가므로 상세도 매장 상태도 없다 — 코드만 담아 되돌린다.
        return WorkOrderCloseResult(
            outcome=_OUTCOME_BY_CODE[exc.error_code], work_order=None, store_status=None
        )


def _complete(closers, work_order_id):
    return _run_close(closers.complete, work_order_id)


def _cancel(closers, work_order_id):
    return _run_close(closers.cancel, work_order_id)


def _order(fx, **overrides):
    """저장소에 넘길 엔티티 한 벌 — 생성 슬롯이 엔티티를 받는다(2026-08-01).

    `now` 는 엔티티 불변식을 채울 뿐 저장되지 않는다(포트 docstring 의 NOTE ).
    그 사실 자체를 재는 것이 `test_w16_entity_supplies_the_row_but_not_the_timestamps` 다.
    """
    kwargs = dict(
        store_id=fx["store_id"],
        installer_name="김기사",
        installer_phone="010-0000-0000",
        scheduled_date=date(2026, 7, 10),
        note="정문 옆 배전반",
        now=_ENTITY_NOW,
    )
    kwargs.update(overrides)
    return WorkOrder.schedule(**kwargs)


def _create(repo, fx, **overrides):
    hub_ids = overrides.pop("hub_ids", [fx["hub_id"]])
    node_ids = overrides.pop("node_ids", [fx["node_id"]])
    return repo.schedule(_order(fx, **overrides), hub_ids=hub_ids, node_ids=node_ids)


def test_w1_create_then_detail_roundtrip(engine, store_fixture):
    repo = _repo(engine)
    created = _create(repo, store_fixture)

    detail = _queries(engine).get_work_order_detail(created.id)
    assert detail is not None
    assert detail.store_name == store_fixture["name"]
    assert detail.status == "SCHEDULED"
    assert detail.installer_name == "김기사"
    kinds = sorted(d.device_kind for d in detail.devices)
    assert kinds == ["HUB", "NODE"]
    macs = {d.mac_address for d in detail.devices}
    assert all(m for m in macs)  # 스냅샷 MAC 채워짐
    node_device = next(d for d in detail.devices if d.device_kind == "NODE")
    assert node_device.node_type == "SENSOR_NODE"  # 라이브 조인
    assert node_device.device_status == "PROVISIONING"


def test_w2_list_filters(engine, store_fixture):
    repo = _repo(engine)
    queries = _queries(engine)
    created = _create(repo, store_fixture)

    listed = queries.list_work_orders(status="SCHEDULED", store_id=store_fixture["store_id"])
    assert [w.id for w in listed] == [created.id]
    assert listed[0].device_count == 2
    assert listed[0].store_name == store_fixture["name"]

    assert queries.list_work_orders(status="COMPLETED", store_id=store_fixture["store_id"]) == []


def test_w3_missing_id_returns_none(engine):
    assert _queries(engine).get_work_order_detail(uuid4()) is None


def _store_status(engine, store_id: UUID) -> str:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT status FROM stores WHERE id = :sid"), {"sid": str(store_id)}
        ).scalar()


def _set_store_status(engine, store_id: UUID, status: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE stores SET status = :st WHERE id = :sid"),
            {"st": status, "sid": str(store_id)},
        )


def test_w5_complete_promotes_onboarding_store(engine, store_fixture):
    repo = _repo(engine)
    created = _create(repo, store_fixture)
    assert _store_status(engine, store_fixture["store_id"]) == "ONBOARDING"

    result = _complete(_Closers(engine), created.id)

    assert result.outcome == "OK"
    assert result.work_order.status == "COMPLETED"
    assert result.work_order.completed_at is not None
    assert result.store_status == "ACTIVE"
    assert _store_status(engine, store_fixture["store_id"]) == "ACTIVE"


def test_w6_complete_idempotent_promotion_when_already_active(engine, store_fixture):
    repo = _repo(engine)
    created = _create(repo, store_fixture)
    _set_store_status(engine, store_fixture["store_id"], "ACTIVE")

    result = _complete(_Closers(engine), created.id)

    assert result.outcome == "OK"
    assert result.store_status == "ACTIVE"


def test_w7_complete_twice_returns_already_closed(engine, store_fixture):
    repo = _repo(engine)
    closers = _Closers(engine)
    created = _create(repo, store_fixture)
    first = _complete(closers, created.id)

    second = _complete(closers, created.id)

    assert second.outcome == "ALREADY_CLOSED"
    detail = _queries(engine).get_work_order_detail(created.id)
    assert detail.completed_at == first.work_order.completed_at
    # cancel도 터미널 상태에서 거부
    assert _cancel(closers, created.id).outcome == "ALREADY_CLOSED"


def test_w8_close_missing_id_returns_not_found(engine):
    closers = _Closers(engine)
    assert _complete(closers, uuid4()).outcome == "NOT_FOUND"
    assert _cancel(closers, uuid4()).outcome == "NOT_FOUND"


def test_w9_cancel_records_canceled_at_and_keeps_store(engine, store_fixture):
    repo = _repo(engine)
    created = _create(repo, store_fixture)

    result = _cancel(_Closers(engine), created.id)

    assert result.outcome == "OK"
    assert result.work_order.status == "CANCELED"
    assert result.work_order.canceled_at is not None
    assert result.work_order.completed_at is None
    assert result.store_status is None
    assert _store_status(engine, store_fixture["store_id"]) == "ONBOARDING"


def test_w10_complete_does_not_promote_inactive_store(engine, store_fixture):
    """어댑터가 엔티티보다 좁다 — `Store.can_activate()` 는 INACTIVE 도 허용한다.

    그 좁힘은 스펙 결정이고(설치 완료는 중지된 매장을 되살리지 않는다), 그 판정은
    `Store.is_awaiting_first_open` 이 진다 — `promote_store` 가 `can_activate()` 를
    묻도록 바꾸면 여기가 빨개진다.
    """
    repo = _repo(engine)
    created = _create(repo, store_fixture)
    _set_store_status(engine, store_fixture["store_id"], "INACTIVE")

    result = _complete(_Closers(engine), created.id)

    assert result.outcome == "OK"
    assert result.work_order.status == "COMPLETED"
    assert result.store_status == "INACTIVE"
    assert _store_status(engine, store_fixture["store_id"]) == "INACTIVE"


def test_w11_concurrent_complete_vs_cancel_exactly_one_wins(engine, store_fixture):
    """두 스레드가 같은 작업서를 동시에 닫으면 FOR UPDATE 직렬화로
    정확히 하나만 OK, 나머지는 ALREADY_CLOSED여야 한다."""
    repo = _repo(engine)
    closers = _Closers(engine)
    created = _create(repo, store_fixture)

    results = {}
    barrier = threading.Barrier(2)

    def close(name, fn):
        barrier.wait()
        results[name] = fn(created.id)

    threads = [
        threading.Thread(target=close, args=("complete", partial(_complete, closers))),
        threading.Thread(target=close, args=("cancel", partial(_cancel, closers))),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    outcomes = sorted(r.outcome for r in results.values())
    assert outcomes == ["ALREADY_CLOSED", "OK"]
    final = _queries(engine).get_work_order_detail(created.id)
    assert final.status in ("COMPLETED", "CANCELED")
    # 승자가 complete였으면 매장 ACTIVE, cancel이었으면 ONBOARDING 유지
    expected_store = "ACTIVE" if final.status == "COMPLETED" else "ONBOARDING"
    assert _store_status(engine, store_fixture["store_id"]) == expected_store


def test_w4_device_delete_keeps_snapshot(engine, store_fixture):
    repo = _repo(engine)
    created = _create(repo, store_fixture)

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM nodes WHERE id = :nid"), {"nid": str(store_fixture["node_id"])})

    detail = _queries(engine).get_work_order_detail(created.id)
    node_device = next(d for d in detail.devices if d.device_kind == "NODE")
    assert node_device.node_id is None  # FK SET NULL
    assert node_device.mac_address.startswith("BB:")  # 스냅샷 유지
    assert node_device.device_status is None  # 라이브 상태 없음


def _work_order_count(engine, store_id: UUID) -> int:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT count(*) FROM work_orders WHERE store_id = cast(:sid as uuid)"),
            {"sid": str(store_id)},
        ).scalar()


def test_w13_missing_hub_raises_and_rolls_back(engine, store_fixture):
    """O0-2 / I-2 — 없는 hub_id를 어댑터에 직접 넘기면 INSERT…SELECT FROM hubs가
    0행 → rowcount==0 → adapter:91 raise HUB_NOT_FOUND. engine.begin() 블록 안
    raise라 방금 INSERT한 work_orders 행까지 전체 롤백된다."""
    repo = _repo(engine)
    assert _work_order_count(engine, store_fixture["store_id"]) == 0

    with pytest.raises(AppException) as exc:
        _create(repo, store_fixture, hub_ids=[uuid4()], node_ids=[])

    assert exc.value.error_code == DeviceErrorCode.HUB_NOT_FOUND
    # 롤백 단언 — 예외 후 이 매장의 work_orders 행이 남지 않아야 한다.
    assert _work_order_count(engine, store_fixture["store_id"]) == 0


def test_w15_cross_store_device_is_refused_by_the_write_predicate(engine, store_fixture):
    """쓰기 술어에 매장 경계가 걸려 있는지 — usecase 검증을 우회해 어댑터를 직접 친다.

    WHY 이 테스트가 있는가(2026-07-31 적대검수 반증): usecase 는 `find_hub(store_id, hub_id)`
    로 경계를 확인하지만 **그건 다른 트랜잭션**이다. 그 사이에 허브가 다른 매장으로 옮겨가면
    스냅샷 SELECT 가 여전히 1행을 찾아 커밋해, 남의 매장 장치의 MAC·이름이 이 작업서에
    영구히 박힌다. FK 는 `hubs.id` 만 보므로 DB 가 못 막는다 —
    `work_order_devices.hub_id` ↔ `work_orders.store_id` 를 묶는 제약이 없다.

    그 창을 재현하는 대신 **결과를 직접 잰다**: 타 매장 장치를 어댑터에 바로 넘겨
    0행 → 예외 → 전체 롤백이 되는지. 술어가 빠지면 이 테스트가 빨개진다.
    """
    other_store, other_hub, other_node = uuid4(), uuid4(), uuid4()
    suffix = str(uuid4())[:8]
    other_hub_mac = f"BB:19:20:{suffix[:2]}:{suffix[2:4]}:{suffix[4:6]}".upper()
    other_node_mac = f"CC:19:20:{suffix[:2]}:{suffix[2:4]}:{suffix[4:6]}".upper()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO stores (id, name, address, region, store_type)"
                " VALUES (:sid, :name, '', '', 'cafe')"
            ),
            {"sid": str(other_store), "name": f"TG192 타매장 {suffix}"},
        )
        # 물건이 먼저다 — 대장(`devices`)에 없는 MAC 은 배치 줄을 못 만든다(20260813_0001).
        seed_devices(conn, (other_hub_mac, "HUB"), (other_node_mac, "SENSOR_NODE"))
        conn.execute(
            text(
                "INSERT INTO hubs (id, store_id, name, mac_address, firmware_version)"
                " VALUES (:hid, :sid, 'other-hub', :mac, '1.0.0')"
            ),
            {"hid": str(other_hub), "sid": str(other_store), "mac": other_hub_mac},
        )
        conn.execute(
            text(
                "INSERT INTO nodes (id, hub_id, name, mac_address, node_type, firmware_version)"
                " VALUES (:nid, :hid, 'other-node', :mac, 'SENSOR_NODE', '1.0.0')"
            ),
            {"nid": str(other_node), "hid": str(other_hub), "mac": other_node_mac},
        )
    try:
        repo = _repo(engine)
        assert _work_order_count(engine, store_fixture["store_id"]) == 0

        # 타 매장 허브 — 존재하지만 이 매장 것이 아니다.
        with pytest.raises(AppException) as exc:
            _create(repo, store_fixture, hub_ids=[other_hub], node_ids=[])
        assert exc.value.error_code == DeviceErrorCode.HUB_NOT_FOUND
        assert _work_order_count(engine, store_fixture["store_id"]) == 0

        # 타 매장 노드 — nodes 에 store_id 가 없어 hubs 조인으로 경계를 친다.
        with pytest.raises(AppException) as exc:
            _create(repo, store_fixture, hub_ids=[], node_ids=[other_node])
        assert exc.value.error_code == DeviceErrorCode.NODE_NOT_FOUND
        assert _work_order_count(engine, store_fixture["store_id"]) == 0
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM nodes WHERE id = :i"), {"i": str(other_node)})
            conn.execute(text("DELETE FROM hubs WHERE id = :i"), {"i": str(other_hub)})
            purge_devices(conn, other_hub_mac, other_node_mac)
            conn.execute(text("DELETE FROM stores WHERE id = :i"), {"i": str(other_store)})


def test_w14_missing_node_raises_and_rolls_back(engine, store_fixture):
    """O0-2 / I-2 — 없는 node_id를 어댑터에 직접 넘기면 INSERT…SELECT FROM nodes가
    0행 → rowcount==0 → adapter:106 raise NODE_NOT_FOUND + work_orders 롤백.
    hub 경로(실재 hub)는 통과시키고 node 경로에서만 0행이 나도록 구성한다."""
    repo = _repo(engine)
    assert _work_order_count(engine, store_fixture["store_id"]) == 0

    with pytest.raises(AppException) as exc:
        _create(repo, store_fixture, hub_ids=[store_fixture["hub_id"]], node_ids=[uuid4()])

    assert exc.value.error_code == DeviceErrorCode.NODE_NOT_FOUND
    assert _work_order_count(engine, store_fixture["store_id"]) == 0


def test_w12_for_update_serializes_concurrent_close_deterministic(engine, store_fixture):
    """O0-1 검증용 — FOR UPDATE(:177) 직렬화를 결정적으로 재는 뮤테이션 테스트.

    w11의 barrier(2)는 GIL+짧은 트랜잭션이라 두 트랜잭션의 read 경쟁 창이 거의
    안 열려 FOR UPDATE 제거를 못 잡는다(뮤턴트 생존, 8/8 초록). 여기서는
    work_orders 상태 SELECT 직후 지연을 주입해 두 read를 확정적으로 겹친다:
      - FOR UPDATE 있으면 두 번째 SELECT가 첫 트랜잭션 락에 블록 → 직렬화 → 하나만 OK
      - FOR UPDATE 제거하면 둘 다 SCHEDULED를 읽어 둘 다 UPDATE 성공 → 둘 다 OK → 빨개짐
    """
    import time

    from sqlalchemy import create_engine, event

    lag_engine = create_engine(DB_URL)

    @event.listens_for(lag_engine, "after_cursor_execute")
    def _lag_after_status_read(conn, cursor, statement, params, context, executemany):
        # U 슬롯의 상태 SELECT 직후에 지연(FOR UPDATE 유무 무관하게 매칭 — 뮤턴트도 잡히게).
        # Core select(work_orders)는 컬럼을 테이블 접두로 렌더하므로 "work_orders.status"가
        # 작업서 행을 **읽는** 문장을 특정한다(잠그는 SELECT + _fetch_detail 투영 둘 다).
        # NOTE 2026-08-02: U 슬롯의 UPDATE 가 `.returning(*work_orders.c)` 라 그 문장에도
        # "work_orders.status" 가 렌더된다 — 전 판본의 "쓰기 쪽은 안 걸린다" 는 이제
        # 거짓이다(매장 잠금만 여전히 stores.status 라 안 걸린다). 방향은 그대로다:
        # 지연이 어디에 붙든 두 트랜잭션의 read 창을 겹치게 만들 뿐이고, `.with_for_update()`
        # 를 지우면 이 테스트가 빨개지는 것을 뮤테이션으로 확인했다.
        # 두 read 문장에 다 붙어도 이 테스트가 필요한 방향(두 트랜잭션의 read 창을 겹치게)
        # 으로만 작용한다 — 지연이 늘수록 뮤턴트(FOR UPDATE 제거)가 더 확실히 드러난다.
        if "work_orders.status" in statement:
            time.sleep(0.5)

    created = _create(_repo(engine), store_fixture)  # 생성은 공용 engine(지연 없음)
    lag_closers = _Closers(lag_engine)

    results = {}
    barrier = threading.Barrier(2)

    def close(name, fn):
        barrier.wait()
        results[name] = fn(created.id)

    threads = [
        threading.Thread(target=close, args=("complete", partial(_complete, lag_closers))),
        threading.Thread(target=close, args=("cancel", partial(_cancel, lag_closers))),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    lag_engine.dispose()

    outcomes = sorted(r.outcome for r in results.values())
    assert outcomes == ["ALREADY_CLOSED", "OK"], (
        f"FOR UPDATE 직렬화 실패 — 두 트랜잭션이 같은 SCHEDULED를 읽어 이중 close: {outcomes}"
    )


def _work_order_row(engine, work_order_id: UUID):
    with engine.connect() as conn:
        return (
            conn.execute(
                text(
                    "SELECT id, status, installer_name, installer_phone, note,"
                    " created_at, updated_at"
                    " FROM work_orders WHERE id = cast(:wid as uuid)"
                ),
                {"wid": str(work_order_id)},
            )
            .mappings()
            .one()
        )


def test_w16_entity_supplies_the_row_but_not_the_timestamps(engine, store_fixture):
    """생성 슬롯이 엔티티를 받은 뒤 **무엇이 저장되고 무엇이 무시되는가**를 실 DB 로 잰다.

    WHY 이 테스트가 있는가(2026-08-01): 생성 경로가 스칼라 다섯을 받는 동안
    `WorkOrder.schedule` 의 프로덕션 호출부가 0이었다. 팩토리를 태우면 `id`(uuid7) ·
    trim 한 이름 · 초기 상태가 엔티티 것이 되지만, **시각 둘은 그렇지 않다** —
    clock 규약 §6 판정 (b)가 `work_orders.created_at` 을 DB 시계로 못박았다
    (목록이 `order_by(scheduled_date asc, created_at asc)` 로 정렬한다).

    그래서 `_ENTITY_NOW` 를 2020년으로 둔다. 어댑터 `.values()` 에 `created_at` 이나
    `updated_at` 을 한 줄 더하면 그 순간 아래 두 단언이 빨개진다(뮤테이션 확인 완료).
    """
    order = _order(store_fixture, installer_name="  박기사  ")
    detail = _repo(engine).schedule(
        order, hub_ids=[store_fixture["hub_id"]], node_ids=[store_fixture["node_id"]]
    )

    # ① 엔티티가 정하는 것 — 반환 투영과 저장 행이 같은 답이어야 한다.
    assert detail.id == order.id
    row = _work_order_row(engine, order.id)
    assert row["id"] == order.id
    # NOTE `work_orders.id` 엔 DB 기본값이 **없다**(마이그레이션 20260706_0001 · 실측
    # `information_schema.columns.column_default IS NULL`). 즉 Hub/Node 와 달리
    # `gen_random_uuid()` 와 겨루던 자리가 아니다 — 전에는 **어댑터가 따로 `uuid7()` 을
    # 불렀고**, 엔티티 id 와 저장 id 가 같다는 보장이 계약에 없었다. 위 `row["id"] ==
    # order.id` 가 그 보장을 세우고, 아래 한 줄은 그 id 를 만든 것이 팩토리임을 잰다.
    assert order.id.version == 7
    assert row["installer_name"] == "박기사"  # 팩토리가 trim 한 값이 그대로 저장됐다
    assert row["status"] == WorkOrderStatus.SCHEDULED.value
    assert row["installer_phone"] == "010-0000-0000"
    assert row["note"] == "정문 옆 배전반"

    # ② 엔티티가 들고 왔지만 저장소가 **안 쓰는 것** — DB 시계가 이긴다.
    assert row["created_at"] != _ENTITY_NOW, (
        "엔티티의 created_at 이 저장됐다 — `.values()` 에 앱 시계가 이어졌다(규약 §6 (b))"
    )
    assert row["updated_at"] != _ENTITY_NOW
    fresh = datetime.now(timezone.utc) - timedelta(minutes=5)
    assert row["created_at"] > fresh
    assert row["updated_at"] > fresh


# ────────────────────────────────────────────────────────────────────────────
# W17/W18 — 정본 R 슬롯 `find` (배치표 §8 신규)
# ────────────────────────────────────────────────────────────────────────────


def test_w17_find_restores_the_whole_entity_including_updated_at(engine, store_fixture):
    """R 슬롯이 **컬럼 전량**을 고른다 — 옆집 조회 투영의 컬럼 목록으로는 못 세운다.

    WHY 이 그물이 있는가. 같은 파일 옆의 조회 어댑터가 쓰는
    `work_order_projections._WORK_ORDER_SELECT_COLUMNS` 에는 `updated_at` 이 **없다**
    (View 가 그 필드를 안 실어서다). `WorkOrder` 는 `updated_at` 이 필수 필드라, 그
    목록을 재사용하면 복원이 ValidationError 로 터진다 — 그래서 이 슬롯은
    `select(work_orders)` 로 전량을 고른다. 아래 첫 단언이 그 전제를 실물로 못박는다.

    NOTE 뮤테이션으로 확인했다: `find` 의 SELECT 를 `_WORK_ORDER_SELECT_COLUMNS` 로 바꾸면
    `updated_at` 이 빠져 `WorkOrder(**row)` 가 ValidationError 로 터진다.

    그리고 View 가 아니라 **엔티티**라야 판정 메서드를 부를 수 있다 — 마지막 두 줄이
    그것을 잰다(View 는 `status` 를 문자열로 실어 `can_complete()` 가 없다).
    """
    from app.core.adapters.outbound.persistence.support.work_order_projections import (
        _WORK_ORDER_SELECT_COLUMNS,
    )

    # 전제 고정: 조회 투영에는 `updated_at` 이 없다(이 슬롯이 그 목록을 못 쓰는 이유).
    assert "updated_at" not in {column.key for column in _WORK_ORDER_SELECT_COLUMNS}

    created = _create(_repo(engine), store_fixture, installer_name="  한기사  ")
    row = _work_order_row(engine, created.id)

    found = _repo(engine).find(created.id)

    assert found is not None
    # 저장값 그대로 — 표시 판정이 섞이면 안 된다.
    assert found.id == created.id
    assert found.store_id == store_fixture["store_id"]
    assert found.installer_name == "한기사"
    assert found.status is WorkOrderStatus.SCHEDULED
    assert found.created_at == row["created_at"]
    assert found.updated_at == row["updated_at"]
    assert found.completed_at is None
    assert found.canceled_at is None
    # 엔티티라서 부를 수 있는 것 — 조회 View 로는 여기까지 못 온다.
    assert found.can_complete() is True


def test_w18_find_returns_none_for_a_missing_id(engine):
    """부재는 예외가 아니라 `None` 이다 — 404 번역은 호출자 몫이다."""
    assert _repo(engine).find(uuid4()) is None


# ────────────────────────────────────────────────────────────────────────────
# W19/W20 — 종료가 정본 U + UnitOfWork 로 접힌 뒤 실 DB 가 재는 두 가지
# ────────────────────────────────────────────────────────────────────────────


def _store_row(engine, store_id: UUID):
    with engine.connect() as conn:
        return (
            conn.execute(
                text("SELECT status, updated_at FROM stores WHERE id = cast(:sid as uuid)"),
                {"sid": str(store_id)},
            )
            .mappings()
            .one()
        )


def test_w19_promotion_moves_the_store_updated_at_and_a_no_op_does_not(engine, store_fixture):
    """승격이 매장 `updated_at` 을 움직이는지 — 그리고 승격이 없으면 안 움직이는지.

    WHY 이 그물이 있는가: 구 `close` 는 `update(StoreRow).values(status="ACTIVE")` 로
    **한 컬럼만** 썼고 `stores` 에 `onupdate` 도 없다. 그래서 승격이 일어나도 매장
    `updated_at` 이 안 움직였다 — 상태는 바뀌었는데 "언제 바뀌었나"는 안 남는 자리였다.
    지금은 매장 정본 U 를 타므로 `updated_at=func.now()` 가 함께 찍힌다.

    뒷문장(승격 없음 → 안 움직임)이 짝으로 필요하다. `promote_store` 가 대상 판정 없이
    U 슬롯을 늘 부르면 통짜 UPDATE 라 아무것도 안 바꿔도 시각이 움직이는데, 그 회귀는
    앞문장만으로는 안 잡힌다.
    """
    store_id = store_fixture["store_id"]
    repo = _repo(engine)

    before = _store_row(engine, store_id)
    assert before["status"] == "ONBOARDING"
    first = _create(repo, store_fixture)
    assert _complete(_Closers(engine), first.id).store_status == "ACTIVE"
    promoted = _store_row(engine, store_id)
    assert promoted["status"] == "ACTIVE"
    assert promoted["updated_at"] > before["updated_at"], (
        "승격이 일어났는데 매장 updated_at 이 안 움직였다 — 한 컬럼만 쓰는 UPDATE 로 되돌아갔다"
    )

    # 이미 ACTIVE — 승격 대상이 아니므로 U 슬롯을 아예 안 탄다.
    second = _create(repo, store_fixture)
    assert _complete(_Closers(engine), second.id).store_status == "ACTIVE"
    assert _store_row(engine, store_id)["updated_at"] == promoted["updated_at"], (
        "승격이 없었는데 매장 updated_at 이 움직였다 — 대상 판정 없이 U 슬롯을 불렀다"
    )


def test_w19b_the_promotion_read_locks_the_store_row(store_fixture):
    """승격 판정을 위해 읽는 매장 행이 **실제 SQL 에서** 잠기는지 — 대역이 아니라 구현을 잰다.

    WHY 이 그물이 있는가: 유닛 쪽 짝
    (`test_complete_locks_the_store_row_it_reads_to_decide_promotion`)은 **대역**이
    `for_update=True` 를 받았는지만 잰다. 포트가 그 인자를 받고도 구현이 무시하면 —
    `if for_update:` 가지를 지우거나 `.with_for_update()` 를 빠뜨리면 — 유닛은 그대로
    초록이고 창만 열린다. 여기서는 발행된 문장을 직접 보고 그 갈림을 막는다.

    잠그지 않으면 이 읽기와 U 슬롯의 락 SELECT 가 **다른 값을 볼 수 있고**, 그러면 낡은
    판정으로 전이를 태운다 — `Store.can_activate()` 가 INACTIVE 도 허용하므로 설치
    완료가 중지된 매장을 되살린다.

    NOTE 공용 `engine` 픽스처를 안 쓴다. 리스너를 달아야 해서 이 테스트만 자기 엔진을 연다.
    """
    from sqlalchemy import create_engine, event

    watched = create_engine(DB_URL)
    store_reads: list[str] = []

    @event.listens_for(watched, "after_cursor_execute")
    def _capture_store_reads(conn, cursor, statement, params, context, executemany):
        # Core select(stores) 는 컬럼을 테이블 접두로 렌더한다 — 매장을 **읽는** 문장만 고른다.
        # UPDATE 는 `SET status=` 로 렌더돼 이 술어에 안 걸린다.
        if statement.lstrip().upper().startswith("SELECT") and "stores.status" in statement:
            store_reads.append(" ".join(statement.split()))

    created = _create(_repo(watched), store_fixture)
    assert _complete(_Closers(watched), created.id).store_status == "ACTIVE"

    assert store_reads, "매장을 읽는 SELECT 가 하나도 안 잡혔다 — 술어가 낡았다"
    unlocked = [q for q in store_reads if "FOR UPDATE" not in q.upper()]
    assert not unlocked, (
        "승격 경로가 매장을 잠그지 않고 읽었다 — `find(for_update=True)` 가 구현까지 안 닿는다:\n"
        + "\n".join(unlocked)
    )


def test_w20_close_timestamps_stay_on_the_db_clock(engine, store_fixture):
    """유스케이스에 **먼 과거 시계**를 주입해도 닫는 시각은 DB 시계다(clock 규약 §6 (c)).

    `WorkOrder.complete()` 가 `now` 를 받아 `completed_at` 을 채우므로 "그 값을
    `.values()` 에 이으면 되겠다"로 읽히기 쉽다. 어댑터의 `_stamp` 가 엔티티 값을
    그대로 넘기도록 바꾸면 아래 단언이 빨개진다 — 같은 행의 `created_at` 이 목록
    정렬 키라 DB 시계에 묶여 있고, 한 행 안에서 두 시계가 갈리면 안 된다.
    """
    repo = _repo(engine)
    created = _create(repo, store_fixture)

    result = _complete(_Closers(engine, clock=lambda: _ENTITY_NOW), created.id)

    assert result.outcome == "OK"
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT completed_at, canceled_at, updated_at, created_at"
                    " FROM work_orders WHERE id = cast(:wid as uuid)"
                ),
                {"wid": str(created.id)},
            )
            .mappings()
            .one()
        )
    assert row["completed_at"] != _ENTITY_NOW, (
        "엔티티의 completed_at 이 저장됐다 — 앱 시계가 `.values()` 에 이어졌다(규약 §6 (c))"
    )
    assert row["updated_at"] != _ENTITY_NOW
    fresh = datetime.now(timezone.utc) - timedelta(minutes=5)
    assert row["completed_at"] > fresh
    assert row["updated_at"] > fresh
    # 취소 시각은 안 찍힌다 — "완료면 completed_at" 짝짓기의 정본이 엔티티다.
    assert row["canceled_at"] is None
    # 통짜 UPDATE 가 `created_at` 을 되쓰지만 값은 안 바뀐다(복원한 저장값 그대로).
    assert row["created_at"] > fresh


def test_w21_cancel_stamps_only_the_canceled_at_column(engine, store_fixture):
    """취소는 `canceled_at` 만 찍는다 — 통짜 UPDATE 가 `completed_at` 을 안 건드린다.

    U 가 통짜라 시각 넷이 전부 `.values()` 에 들어간다. `_stamp` 가 "엔티티가 채웠나"
    를 안 보고 무조건 `func.now()` 를 넣으면 취소가 완료 시각까지 찍는다.
    """
    repo = _repo(engine)
    created = _create(repo, store_fixture)

    result = _cancel(_Closers(engine), created.id)

    assert result.outcome == "OK"
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT status, completed_at, canceled_at FROM work_orders WHERE id = cast(:wid as uuid)"
                ),
                {"wid": str(created.id)},
            )
            .mappings()
            .one()
        )
    assert row["status"] == "CANCELED"
    assert row["completed_at"] is None
    assert row["canceled_at"] is not None


def test_w22_a_failed_promotion_rolls_back_the_work_order_transition(engine, store_fixture):
    """**작업서 전이와 매장 승격이 한 트랜잭션**인지 잰다(완료 usecase docstring).

    갈리면 작업서는 COMPLETED 인데 매장은 ONBOARDING 에 남는다 — 설치 SOP 3단계가
    "완료됐는데 매장이 안 열림" 으로 굳고, 재시도는 ALREADY_CLOSED 라 손으로 DB 를
    고치는 것 말고 길이 없다.

    승격을 **자연스럽게** 실패시킨다: `PostgresStoreRepository.find` 는 저장값 그대로
    엄격하게 재구성하므로 `schedule` JSONB 가 깨진 매장에서 그대로 터진다. 그 창은
    그쪽 슬롯 docstring 이 "남은 창(닫았다고 쓰지 않는다)" 으로 이미 적어 둔 것이고,
    여기서는 그것을 **주입 없는 실패원**으로 쓴다. 파이썬 예외라 DB 트랜잭션이
    오염되지 않는다 — 세션이 죽는 실패(PK 위반 등)로 재면 롤백을 지워도 커밋이 함께
    실패해 그 갈래가 안 재진다.

    잠그는 순서가 work_orders → stores 라 실패 시점에 작업서 UPDATE 는 이미 발행돼
    있다. 되돌리는 것은 `UnitOfWork` 뿐이다.

    **뮤테이션 실측(2026-08-02):** ① `write_tx` 합류 분기 제거 · ②
    `SqlAlchemyUnitOfWork.__exit__` 롤백→커밋 · ③ usecase 의 `with self._uow:` 벗기기 —
    셋 다 작업서가 COMPLETED 로 남아 여기서 빨개진다. ①·②는 이 파일의 W5~W21 이
    하나도 못 잡던 것이다.
    """
    repo = _repo(engine)
    created = _create(repo, store_fixture)
    assert _store_status(engine, store_fixture["store_id"]) == "ONBOARDING"
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE stores SET schedule = cast(:s as jsonb) WHERE id = cast(:sid as uuid)"),
            {"s": '{"operating": "부서진 값"}', "sid": str(store_fixture["store_id"])},
        )

    # 여기가 **매장 커미셔닝 경로**다 — 깨진 schedule 이 막는 다섯 중 하나이고,
    # 2026-08-05 부터 다섯이 같은 코드를 낸다(`_store` 한 자리에서 번역한다).
    with pytest.raises(AppException) as exc:
        _Closers(engine).complete.execute(work_order_id=created.id)
    assert exc.value.error_code is StoreErrorCode.STORE_SCHEDULE_CORRUPTED

    with engine.connect() as conn:
        row = (
            conn.execute(
                text("SELECT status, completed_at FROM work_orders WHERE id = cast(:wid as uuid)"),
                {"wid": str(created.id)},
            )
            .mappings()
            .one()
        )
    assert row["status"] == WorkOrderStatus.SCHEDULED.value, (
        "승격이 터졌는데 작업서 전이가 커밋됐다 — 작업서는 COMPLETED, 매장은 ONBOARDING"
    )
    assert row["completed_at"] is None
    assert _store_status(engine, store_fixture["store_id"]) == "ONBOARDING"
