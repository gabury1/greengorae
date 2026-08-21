"""존별 현재 모드 조회(`ZoneModeQueries`) 실 DB 통합 테스트.

단위 계약 테스트(`tests/unit/test_zone_mode_queries_contract.py`)는 세션 대역이라 문장 모양과
조립 규칙만 본다 — `DISTINCT ON` 이 실제로 존마다 **어느 행**을 남기는지, 취소된 행과 미래
행이 진짜로 걸러지는지, 매장 경계가 남의 존을 막는지는 그 그물 밖이다. 이 파일이 그 자리를
맡는다. 로컬 Postgres 가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

이 조회에서만 재야 하는 것이 셋이다.

- **존 N개가 한 번에 나온다.** 이 슬롯의 존재 이유가 그것이다(존마다 `LIMIT 1` 을 돌면
  N+1). 문장 수는 대역이 재고, *"N개가 전부 제 답을 들고 나오는가"* 는 여기가 잰다.
- **지시가 없는 존이 목록에서 안 빠진다.** 조인 안쪽을 주어로 삼으면 그 존이 통째로
  사라지는데, 그때도 다른 존들은 멀쩡히 나와서 화면만 보고는 못 알아챈다.
- **`DISTINCT ON` 의 정렬이 곧 답이다.** 방향이 뒤집혀도 문장은 유효하고 결과도 그럴듯해서,
  같은 존에 지시가 여럿 쌓인 상태라야 갈린다.

NOTE **`required_tables` 를 반드시 넘긴다.** 마이그레이션이 안 붙은 DB 에서 이 파일이
**조용히 skip** 되면 새 조회 구현이 검증 0 인 채로 초록이 된다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.queries.postgres_zone_mode_queries import (
    PostgresZoneModeQueries,
)
from app.core.domain.models.zone.enums.operation_mode import OperationMode

from tests.integration.conftest import DB_URL, make_integration_engine


# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
STORE_ID = UUID("019701ce-0000-7000-8000-0000000f3a01")
OTHER_STORE_ID = UUID("019701ce-0000-7000-8000-0000000f3a02")
HALL_ID = UUID("019701ce-0000-7000-8000-0000000f3b01")
KITCHEN_ID = UUID("019701ce-0000-7000-8000-0000000f3b02")
TERRACE_ID = UUID("019701ce-0000-7000-8000-0000000f3b03")
# 남의 매장 존. 매장 경계가 실제로 막는지를 재는 유일한 재료다.
FOREIGN_ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f3b04")

NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)
_ZONE_IDS = [HALL_ID, KITCHEN_ID, TERRACE_ID, FOREIGN_ZONE_ID]


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL,
        required_tables={"zone_operation_modes": "20260821_0002_add_zone_operation_modes"},
    )
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        # 자식 → 부모 순서다. `zone_operation_modes` 는 NO ACTION 이라 존보다 먼저 지우지
        # 않으면 존 DELETE 가 FK 로 막힌다.
        conn.execute(
            text("delete from zone_operation_modes where zone_id = any(:ids)"),
            {"ids": [str(zone_id) for zone_id in _ZONE_IDS]},
        )
        conn.execute(
            text("delete from zones where store_id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )
        conn.execute(
            text("delete from stores where id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )


def _seed(engine) -> None:
    with engine.begin() as conn:
        for store_id, name in ((STORE_ID, "모드 매장"), (OTHER_STORE_ID, "모드 남의 매장")):
            conn.execute(
                text(
                    """
                    insert into stores (id, name, address, region, store_type, status)
                    values (:id, :name, '주소', '지역', 'CAFE', 'ACTIVE')
                    """
                ),
                {"id": str(store_id), "name": name},
            )
        # `created_at` 을 명시로 준다 — 정렬 축이라서다. 한 트랜잭션 안에서 `now()` 는
        # 트랜잭션 시작 시각 하나라, 기본값에 맡기면 세 존의 값이 같아져 차례가 안 정해진다.
        seeded = (
            (HALL_ID, STORE_ID, "홀", NOW - timedelta(days=3)),
            (KITCHEN_ID, STORE_ID, "주방", NOW - timedelta(days=2)),
            (TERRACE_ID, STORE_ID, "테라스", NOW - timedelta(days=1)),
            (FOREIGN_ZONE_ID, OTHER_STORE_ID, "남의 홀", NOW - timedelta(days=3)),
        )
        for zone_id, store_id, name, created_at in seeded:
            conn.execute(
                text(
                    """
                    insert into zones (id, store_id, name, created_at)
                    values (:id, :store_id, :name, :created_at)
                    """
                ),
                {
                    "id": str(zone_id),
                    "store_id": str(store_id),
                    "name": name,
                    "created_at": created_at,
                },
            )


def _queries(engine) -> PostgresZoneModeQueries:
    return PostgresZoneModeQueries(sessionmaker(engine))


def _insert(
    engine,
    zone_id: UUID,
    mode: OperationMode,
    effective_at: datetime,
    *,
    cancelled_at: datetime | None = None,
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into zone_operation_modes (id, zone_id, mode, effective_at, cancelled_at)
                values (:id, :zone_id, :mode, :effective_at, :cancelled_at)
                """
            ),
            {
                "id": str(uuid4()),
                "zone_id": str(zone_id),
                "mode": mode.value,
                "effective_at": effective_at,
                "cancelled_at": cancelled_at,
            },
        )


def _by_zone(views) -> dict[UUID, object]:
    return {view.zone_id: view for view in views}


# ---------------------------------------------------------------------------- #
# 존 N개가 한 번에                                                                #
# ---------------------------------------------------------------------------- #


def test_every_zone_of_the_store_comes_back_in_one_call(engine):
    """존 셋이 각자의 답을 들고 한 번에 나온다 — 이 슬롯의 존재 이유다.

    홀은 수동(복귀 예약 있음) · 주방은 지시가 아예 없음 · 테라스는 무른 지시만 있음.
    셋의 사연이 다른데도 한 호출로 끝나야 화면이 N+1 없이 목록을 그린다.
    """
    _insert(engine, HALL_ID, OperationMode.MANUAL, NOW - timedelta(hours=1))
    _insert(engine, HALL_ID, OperationMode.AUTO, NOW + timedelta(hours=8))
    _insert(
        engine,
        TERRACE_ID,
        OperationMode.MANUAL,
        NOW - timedelta(hours=2),
        cancelled_at=NOW - timedelta(hours=1),
    )

    views = _queries(engine).find_modes_by_store(store_id=STORE_ID, now=NOW)

    assert [view.zone_id for view in views] == [HALL_ID, KITCHEN_ID, TERRACE_ID], (
        "존이 만들어진 차례가 아니다 — 형제 조회 포트와 순서가 갈리면 두 화면이 다르게 그린다"
    )
    assert [view.zone_name for view in views] == ["홀", "주방", "테라스"]

    by_zone = _by_zone(views)
    assert by_zone[HALL_ID].mode is OperationMode.MANUAL
    assert by_zone[HALL_ID].effective_at == NOW - timedelta(hours=1)
    assert by_zone[HALL_ID].until == NOW + timedelta(hours=8), "복귀 예약이 '언제까지' 로 안 실렸다"

    # 지시가 없는 존 — 목록에서 빠지지 않고 `AUTO` 로 뜬다.
    assert by_zone[KITCHEN_ID].mode is OperationMode.AUTO
    assert by_zone[KITCHEN_ID].effective_at is None
    assert by_zone[KITCHEN_ID].until is None

    # 무른 지시뿐인 존 — 취소된 행은 없는 것과 같으므로 역시 `AUTO` 다.
    assert by_zone[TERRACE_ID].mode is OperationMode.AUTO
    assert by_zone[TERRACE_ID].effective_at is None


def test_a_store_without_zones_is_an_empty_list(engine):
    """존이 없으면 빈 목록이다 — **매장이 없어도** 마찬가지고, 존재 판정은 이 슬롯의 일이 아니다."""
    absent = UUID("019701ce-0000-7000-8000-0000000f3aff")
    assert _queries(engine).find_modes_by_store(store_id=absent, now=NOW) == []


# ---------------------------------------------------------------------------- #
# 어느 행이 남는가 — `DISTINCT ON` 의 정렬이 곧 답이다                             #
# ---------------------------------------------------------------------------- #


def test_the_latest_directive_wins_within_a_zone(engine):
    """한 존에 지시가 쌓이면 **가장 늦은** 것이 지금 모드다 — 방향이 뒤집히면 어제의 답이 뜬다."""
    _insert(engine, HALL_ID, OperationMode.MANUAL, NOW - timedelta(hours=3))
    _insert(engine, HALL_ID, OperationMode.AUTO, NOW - timedelta(hours=2))
    _insert(engine, HALL_ID, OperationMode.MANUAL, NOW - timedelta(hours=1))

    hall = _by_zone(_queries(engine).find_modes_by_store(store_id=STORE_ID, now=NOW))[HALL_ID]

    assert hall.mode is OperationMode.MANUAL
    assert hall.effective_at == NOW - timedelta(hours=1)


def test_the_earliest_future_directive_is_the_until(engine):
    """*"언제까지"* 는 미래 지시 중 가장 **이른** 것이다 — 정렬 방향이 위와 반대다."""
    _insert(engine, HALL_ID, OperationMode.MANUAL, NOW - timedelta(hours=1))
    _insert(engine, HALL_ID, OperationMode.AUTO, NOW + timedelta(hours=2))
    _insert(engine, HALL_ID, OperationMode.MANUAL, NOW + timedelta(hours=9))

    hall = _by_zone(_queries(engine).find_modes_by_store(store_id=STORE_ID, now=NOW))[HALL_ID]

    assert hall.until == NOW + timedelta(hours=2)


def test_a_future_directive_is_not_the_current_mode(engine):
    """예약만 있는 존은 아직 `AUTO` 다 — 미래 행이 지금 답으로 새면 예약이 즉시 발동한다."""
    _insert(engine, HALL_ID, OperationMode.MANUAL, NOW + timedelta(hours=1))

    hall = _by_zone(_queries(engine).find_modes_by_store(store_id=STORE_ID, now=NOW))[HALL_ID]

    assert hall.mode is OperationMode.AUTO
    assert hall.effective_at is None
    # 그래도 *"언제부터 바뀐다"* 는 실린다 — 그 값은 모드에 매이지 않는다(View docstring).
    assert hall.until == NOW + timedelta(hours=1)


def test_a_cancelled_reservation_is_not_an_until(engine):
    """무른 예약은 *"언제까지"* 가 아니다 — 술어가 빠지면 화면이 없는 복귀를 약속한다."""
    _insert(engine, HALL_ID, OperationMode.MANUAL, NOW - timedelta(hours=1))
    _insert(
        engine,
        HALL_ID,
        OperationMode.AUTO,
        NOW + timedelta(hours=8),
        cancelled_at=NOW - timedelta(minutes=1),
    )

    hall = _by_zone(_queries(engine).find_modes_by_store(store_id=STORE_ID, now=NOW))[HALL_ID]

    assert hall.mode is OperationMode.MANUAL
    assert hall.until is None


# ---------------------------------------------------------------------------- #
# 매장 경계                                                                      #
# ---------------------------------------------------------------------------- #


def test_a_foreign_store_zone_never_appears(engine):
    """남의 매장 존은 목록에 없다 — 그 존에 지시가 실재해도 그렇다."""
    _insert(engine, FOREIGN_ZONE_ID, OperationMode.MANUAL, NOW - timedelta(hours=1))

    views = _queries(engine).find_modes_by_store(store_id=STORE_ID, now=NOW)

    assert FOREIGN_ZONE_ID not in _by_zone(views)
    # 대조군 — 제 매장으로 물으면 보인다. 없어야 할 것이 없는 게 아니라 경계가 막은 것이다.
    foreign = _by_zone(_queries(engine).find_modes_by_store(store_id=OTHER_STORE_ID, now=NOW))
    assert foreign[FOREIGN_ZONE_ID].mode is OperationMode.MANUAL


def test_a_sibling_zone_directive_does_not_leak(engine):
    """존 축이 살아 있다 — 형제 존의 지시가 섞이면 한 매장의 모드가 전부 같아진다."""
    _insert(engine, HALL_ID, OperationMode.MANUAL, NOW - timedelta(hours=1))

    by_zone = _by_zone(_queries(engine).find_modes_by_store(store_id=STORE_ID, now=NOW))

    assert by_zone[HALL_ID].mode is OperationMode.MANUAL
    assert by_zone[KITCHEN_ID].mode is OperationMode.AUTO
    assert by_zone[TERRACE_ID].mode is OperationMode.AUTO
