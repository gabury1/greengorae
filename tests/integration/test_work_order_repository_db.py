"""TG-192 통합 테스트 — PostgresWorkOrderRepository.

로컬 Postgres(compose)가 떠 있고 work_orders 테이블이 있을 때만 실행 — 아니면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

시나리오 (Phase A):
  W1  create → detail 왕복 — 허브 1 + 노드 1, store_name/MAC 스냅샷/디바이스 kind 확인
  W2  list — status/store_id 필터 + device_count
  W3  없는 id 상세 → None
  W4  장치 삭제 후에도 detail에 스냅샷(mac) 유지, live 필드는 None (FK SET NULL)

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
"""

from __future__ import annotations

import threading
from datetime import date, datetime, timedelta, timezone
from functools import partial
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.domain.models.ops.work_order import WorkOrder
from tests.integration.conftest import make_integration_engine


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
    with engine.begin() as conn:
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
            {
                "hid": str(hub_id),
                "sid": str(store_id),
                "mac": f"AA:19:20:{suffix[:2]}:{suffix[2:4]}:{suffix[4:6]}".upper(),
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO nodes (id, hub_id, name, mac_address, node_type, firmware_version)
                VALUES (:nid, :hid, 'tg192-node', :mac, 'SENSOR_NODE', '1.0.0')
                """
            ),
            {
                "nid": str(node_id),
                "hid": str(hub_id),
                "mac": f"BB:19:20:{suffix[:2]}:{suffix[2:4]}:{suffix[4:6]}".upper(),
            },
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
        conn.execute(text("DELETE FROM stores WHERE id = :sid"), {"sid": str(store_id)})


def _repo(engine):
    from sqlalchemy.orm import sessionmaker

    from app.core.adapters.outbound.persistence.postgres_work_order_repository import (
        PostgresWorkOrderRepository,
    )

    return PostgresWorkOrderRepository(sessionmaker(engine))


def _queries(engine):
    """조회 구현(`PostgresWorkOrderQueries`) — 정본과 같은 session_factory 하나만 받는다.

    목록·상세 투영은 정본 저장소에서 이쪽으로 옮겨갔다(파일 단위 독립성 계약).
    """
    from sqlalchemy.orm import sessionmaker

    from app.core.adapters.outbound.persistence.postgres_work_order_queries import (
        PostgresWorkOrderQueries,
    )

    return PostgresWorkOrderQueries(sessionmaker(engine))


def _complete(repo, work_order_id):
    """구 `complete_work_order(id)` — 이제 원자 `close` 의 한 outcome 이다.

    호출부를 헬퍼로 감싸는 이유는 이 파일의 시나리오 이름(W5~W12)이 완료/취소를 축으로
    쓰여 있어서다. 검증 내용은 그대로 두고 부르는 문장만 새 계약에 맞춘다.
    """
    return repo.close(work_order_id, outcome=WorkOrderStatus.COMPLETED)


def _cancel(repo, work_order_id):
    return repo.close(work_order_id, outcome=WorkOrderStatus.CANCELED)


def _order(fx, **overrides):
    """저장소에 넘길 엔티티 한 벌 — 생성 슬롯이 엔티티를 받는다(2026-08-01).

    `now` 는 엔티티 불변식을 채울 뿐 저장되지 않는다(포트 docstring 의 ⚠️).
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

    result = _complete(repo, created.id)

    assert result.outcome == "OK"
    assert result.work_order.status == "COMPLETED"
    assert result.work_order.completed_at is not None
    assert result.store_status == "ACTIVE"
    assert _store_status(engine, store_fixture["store_id"]) == "ACTIVE"


def test_w6_complete_idempotent_promotion_when_already_active(engine, store_fixture):
    repo = _repo(engine)
    created = _create(repo, store_fixture)
    _set_store_status(engine, store_fixture["store_id"], "ACTIVE")

    result = _complete(repo, created.id)

    assert result.outcome == "OK"
    assert result.store_status == "ACTIVE"


def test_w7_complete_twice_returns_already_closed(engine, store_fixture):
    repo = _repo(engine)
    created = _create(repo, store_fixture)
    first = _complete(repo, created.id)

    second = _complete(repo, created.id)

    assert second.outcome == "ALREADY_CLOSED"
    detail = _queries(engine).get_work_order_detail(created.id)
    assert detail.completed_at == first.work_order.completed_at
    # cancel도 터미널 상태에서 거부
    assert _cancel(repo, created.id).outcome == "ALREADY_CLOSED"


def test_w8_close_missing_id_returns_not_found(engine):
    repo = _repo(engine)
    assert _complete(repo, uuid4()).outcome == "NOT_FOUND"
    assert _cancel(repo, uuid4()).outcome == "NOT_FOUND"


def test_w9_cancel_records_canceled_at_and_keeps_store(engine, store_fixture):
    repo = _repo(engine)
    created = _create(repo, store_fixture)

    result = _cancel(repo, created.id)

    assert result.outcome == "OK"
    assert result.work_order.status == "CANCELED"
    assert result.work_order.canceled_at is not None
    assert result.work_order.completed_at is None
    assert result.store_status is None
    assert _store_status(engine, store_fixture["store_id"]) == "ONBOARDING"


def test_w10_complete_does_not_promote_inactive_store(engine, store_fixture):
    repo = _repo(engine)
    created = _create(repo, store_fixture)
    _set_store_status(engine, store_fixture["store_id"], "INACTIVE")

    result = _complete(repo, created.id)

    assert result.outcome == "OK"
    assert result.work_order.status == "COMPLETED"
    assert result.store_status == "INACTIVE"
    assert _store_status(engine, store_fixture["store_id"]) == "INACTIVE"


def test_w11_concurrent_complete_vs_cancel_exactly_one_wins(engine, store_fixture):
    """두 스레드가 같은 작업서를 동시에 닫으면 FOR UPDATE 직렬화로
    정확히 하나만 OK, 나머지는 ALREADY_CLOSED여야 한다."""
    repo = _repo(engine)
    created = _create(repo, store_fixture)

    results = {}
    barrier = threading.Barrier(2)

    def close(name, fn):
        barrier.wait()
        results[name] = fn(created.id)

    threads = [
        threading.Thread(target=close, args=("complete", partial(_complete, repo))),
        threading.Thread(target=close, args=("cancel", partial(_cancel, repo))),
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
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO stores (id, name, address, region, store_type)"
                " VALUES (:sid, :name, '', '', 'cafe')"
            ),
            {"sid": str(other_store), "name": f"TG192 타매장 {suffix}"},
        )
        conn.execute(
            text(
                "INSERT INTO hubs (id, store_id, name, mac_address, firmware_version)"
                " VALUES (:hid, :sid, 'other-hub', :mac, '1.0.0')"
            ),
            {
                "hid": str(other_hub),
                "sid": str(other_store),
                "mac": f"BB:19:20:{suffix[:2]}:{suffix[2:4]}:{suffix[4:6]}".upper(),
            },
        )
        conn.execute(
            text(
                "INSERT INTO nodes (id, hub_id, name, mac_address, node_type, firmware_version)"
                " VALUES (:nid, :hid, 'other-node', :mac, 'SENSOR_NODE', '1.0.0')"
            ),
            {
                "nid": str(other_node),
                "hid": str(other_hub),
                "mac": f"CC:19:20:{suffix[:2]}:{suffix[2:4]}:{suffix[4:6]}".upper(),
            },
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
        # close의 상태 SELECT 직후에 지연(FOR UPDATE 유무 무관하게 매칭 — 뮤턴트도 잡히게).
        # Core select(work_orders)는 컬럼을 테이블 접두로 렌더하므로 "work_orders.status"가
        # 작업서 행을 **읽는** 문장을 특정한다(잠그는 SELECT + _fetch_detail 투영 둘 다).
        # 쓰기 쪽은 안 걸린다: stores 잠금은 stores.status, work_orders UPDATE는 bare status.
        # 두 read 문장에 다 붙어도 이 테스트가 필요한 방향(두 트랜잭션의 read 창을 겹치게)
        # 으로만 작용한다 — 지연이 늘수록 뮤턴트(FOR UPDATE 제거)가 더 확실히 드러난다.
        if "work_orders.status" in statement:
            time.sleep(0.5)

    created = _create(_repo(engine), store_fixture)  # 생성은 공용 engine(지연 없음)
    lag_repo = _repo(lag_engine)

    results = {}
    barrier = threading.Barrier(2)

    def close(name, fn):
        barrier.wait()
        results[name] = fn(created.id)

    threads = [
        threading.Thread(target=close, args=("complete", partial(_complete, lag_repo))),
        threading.Thread(target=close, args=("cancel", partial(_cancel, lag_repo))),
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
    # ⚠️ `work_orders.id` 엔 DB 기본값이 **없다**(마이그레이션 20260706_0001 · 실측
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

    ⚠️ 뮤테이션으로 확인했다: `find` 의 SELECT 를 `_WORK_ORDER_SELECT_COLUMNS` 로 바꾸면
    `updated_at` 이 빠져 `WorkOrder(**row)` 가 ValidationError 로 터진다.

    그리고 View 가 아니라 **엔티티**라야 판정 메서드를 부를 수 있다 — 마지막 두 줄이
    그것을 잰다(View 는 `status` 를 문자열로 실어 `can_complete()` 가 없다).
    """
    from app.core.adapters.outbound.persistence.work_order_projections import (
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
