"""존 운영 모드(`zone_operation_modes`) 저장소 실 DB 통합 테스트.

단위 계약 테스트(`tests/unit/test_zone_operation_mode_repository_contract.py`)는 세션 대역이라
SQL 문자열과 시그니처만 본다 — 술어가 실제로 미래 행과 취소된 행을 걸러 내는지, 취소가 진짜로
행에 저장되는지, 삽입이 터졌을 때 그 취소까지 되감기는지는 그 그물 밖이다. 이 파일이 그 자리를
맡는다. 로컬 Postgres 가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

이 저장소에서만 재야 하는 것이 셋이다.

- **미래 행은 아직 답이 아니다.** *"8시간 뒤 자동"* 을 예약해 둔 존은 지금 여전히 수동이다 —
  그 행이 지금 답으로 잡히면 사장님이 누른 수동이 즉시 무시된다. 대역으로는 부등호가
  문장에 있다는 것까지만 보이고, 그것이 무엇을 거르는지는 DB 만 안다.
- **취소된 행은 없는 것과 같다.** 소프트 취소라 행이 남아 있으므로(D5), 술어 한 줄이 빠지면
  무른 예약이 계속 답을 낸다.
- **취소와 삽입이 한 트랜잭션이다.** 삽입이 터졌는데 취소만 남으면 사장님은 예약이 사라진
  채로 남는다 — 실제 트랜잭션이라야 보인다.

NOTE **`required_tables` 를 반드시 넘긴다.** 마이그레이션이 안 붙은 DB 에서 이 파일이
**조용히 skip** 되면 새 저장소가 검증 0 인 채로 초록이 된다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.repositories.postgres_zone_operation_mode_repository import (
    PostgresZoneOperationModeRepository,
)
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.operation_mode import ZoneOperationMode

from tests.integration.conftest import DB_URL, make_integration_engine


# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
STORE_ID = UUID("019701ce-0000-7000-8000-0000000f2a01")
ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f2b01")
OTHER_ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f2b02")

NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)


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
        # 자식 → 부모 순서다(FK 방향이 그렇다). 앞선 실패가 남긴 잔재 위에서도 픽스처가
        # 서야 하므로 존재 여부를 안 묻고 지운다. `zone_operation_modes` 는 **CASCADE 가
        # 아니라 NO ACTION** 이라 존보다 먼저 지우지 않으면 존 DELETE 가 FK 로 막힌다.
        conn.execute(
            text("delete from zone_operation_modes where zone_id = any(:ids)"),
            {"ids": [str(ZONE_ID), str(OTHER_ZONE_ID)]},
        )
        conn.execute(text("delete from zones where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '모드 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        for zone_id, name in ((ZONE_ID, "홀"), (OTHER_ZONE_ID, "주방")):
            conn.execute(
                text("insert into zones (id, store_id, name) values (:id, :store_id, :name)"),
                {"id": str(zone_id), "store_id": str(STORE_ID), "name": name},
            )


def _repo(engine) -> PostgresZoneOperationModeRepository:
    return PostgresZoneOperationModeRepository(sessionmaker(engine))


def _directive(
    mode: OperationMode,
    effective_at: datetime,
    *,
    row_id: UUID | None = None,
    zone_id: UUID = ZONE_ID,
) -> ZoneOperationMode:
    return ZoneOperationMode(
        id=row_id or uuid4(),
        zone_id=zone_id,
        mode=mode,
        effective_at=effective_at,
        created_at=NOW,
    )


def _insert(engine, mode: OperationMode, effective_at: datetime, *, cancelled_at=None) -> UUID:
    """저장소를 안 거치고 행 하나를 심는다 — 취소된 행처럼 슬롯이 못 만드는 상태를 만들 때만."""
    row_id = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into zone_operation_modes (id, zone_id, mode, effective_at, cancelled_at)
                values (:id, :zone_id, :mode, :effective_at, :cancelled_at)
                """
            ),
            {
                "id": str(row_id),
                "zone_id": str(ZONE_ID),
                "mode": mode.value,
                "effective_at": effective_at,
                "cancelled_at": cancelled_at,
            },
        )
    return row_id


def _db_now(engine) -> datetime:
    """DB 시계를 읽는다 — `schedule` 이 *미래* 를 가르는 기준이 이 시계라서다.

    이 파일의 `NOW` 는 판정 슬롯(`find_effective`)에 인자로 넘기는 값이라 어떤 값이어도
    되지만, 예약 슬롯에는 넘길 자리가 없다(포트 docstring — 술어와 스탬프가 같은 값을
    봐야 그 사이에 창이 없다). 그래서 *"이미 효력이 시작된"* 과 *"아직 미래인"* 을 여기
    상수로 지으면 테스트를 도는 시각에 따라 답이 갈린다.
    """
    with engine.connect() as conn:
        return conn.execute(text("select now()")).scalar_one()


def _rows(engine, zone_id: UUID = ZONE_ID) -> list[tuple]:
    with engine.connect() as conn:
        return [
            (row.mode, row.effective_at, row.cancelled_at)
            for row in conn.execute(
                text(
                    """
                    select mode, effective_at, cancelled_at from zone_operation_modes
                    where zone_id = :zone_id order by effective_at
                    """
                ),
                {"zone_id": str(zone_id)},
            )
        ]


# ---------------------------------------------------------------------------- #
# 판정 — 무엇이 "지금" 인가                                                       #
# ---------------------------------------------------------------------------- #


def test_find_effective_returns_the_latest_directive_that_already_started(engine):
    """앞선 것이 여럿이면 **가장 늦은** 것이 답이다 — 수동 → 자동 → 수동이 쌓인 존."""
    repo = _repo(engine)
    _insert(engine, OperationMode.MANUAL, NOW - timedelta(hours=3))
    _insert(engine, OperationMode.AUTO, NOW - timedelta(hours=2))
    _insert(engine, OperationMode.MANUAL, NOW - timedelta(hours=1))

    effective = repo.find_effective(zone_id=ZONE_ID, now=NOW)

    assert effective is not None
    assert effective.mode is OperationMode.MANUAL
    assert effective.effective_at == NOW - timedelta(hours=1)


def test_a_future_directive_is_not_effective_yet(engine):
    """예약은 아직 답이 아니다 — 잡히면 사장님이 누른 수동이 즉시 무시된다."""
    repo = _repo(engine)
    _insert(engine, OperationMode.AUTO, NOW + timedelta(hours=8))

    assert repo.find_effective(zone_id=ZONE_ID, now=NOW) is None
    # 대조군 — 그 시각이 지나면 같은 행이 답이 된다. 없어야 할 것이 없는 게 아니라 시각이 막은 것이다.
    later = repo.find_effective(zone_id=ZONE_ID, now=NOW + timedelta(hours=8))
    assert later is not None and later.mode is OperationMode.AUTO


def test_the_boundary_includes_the_very_moment(engine):
    """정각 경계는 **포함**이다 — 5분 틱이 정각에 도는 물건이라 여기서 밀리면 복귀가 한 틱 늦는다."""
    repo = _repo(engine)
    _insert(engine, OperationMode.MANUAL, NOW)

    assert repo.find_effective(zone_id=ZONE_ID, now=NOW) is not None


def test_a_cancelled_directive_is_invisible(engine):
    """취소는 소프트라 행이 남는다(D5) — 술어 한 줄이 빠지면 무른 예약이 계속 답을 낸다."""
    repo = _repo(engine)
    _insert(
        engine,
        OperationMode.MANUAL,
        NOW - timedelta(hours=1),
        cancelled_at=NOW - timedelta(minutes=30),
    )

    assert repo.find_effective(zone_id=ZONE_ID, now=NOW) is None
    # 대조군 — 같은 좌표의 살아 있는 행은 잡힌다.
    _insert(engine, OperationMode.MANUAL, NOW - timedelta(hours=1))
    assert repo.find_effective(zone_id=ZONE_ID, now=NOW) is not None


def test_find_effective_does_not_read_a_sibling_zone(engine):
    """존 축 하나로 묻는다 — 형제 존의 지시가 섞이면 한 매장의 모드가 전부 같아진다."""
    repo = _repo(engine)
    repo.schedule(zone_id=OTHER_ZONE_ID, rows=[_directive(OperationMode.MANUAL, NOW, zone_id=OTHER_ZONE_ID)])

    assert repo.find_effective(zone_id=ZONE_ID, now=NOW) is None
    assert repo.find_effective(zone_id=OTHER_ZONE_ID, now=NOW) is not None


# ---------------------------------------------------------------------------- #
# 예약 — 살아 있는 미래 행을 먼저 접는다                                          #
# ---------------------------------------------------------------------------- #


def test_schedule_cancels_the_living_future_reservation(engine):
    """새 예약이 지난 예약을 **접는다** — 안 접으면 그 `AUTO` 가 나중에 혼자 발동한다."""
    repo = _repo(engine)
    base = _db_now(engine)
    reservation_at = base + timedelta(hours=8)
    repo.schedule(
        zone_id=ZONE_ID,
        rows=[
            _directive(OperationMode.MANUAL, base - timedelta(hours=1)),
            _directive(OperationMode.AUTO, reservation_at),
        ],
    )

    repo.schedule(zone_id=ZONE_ID, rows=[_directive(OperationMode.MANUAL, base + timedelta(minutes=1))])

    stored = _rows(engine)
    cancelled = [row for row in stored if row[2] is not None]
    assert [(row[0], row[1]) for row in cancelled] == [(OperationMode.AUTO.value, reservation_at)], (
        "접힌 것이 그 미래 예약 하나가 아니다"
    )


def test_schedule_leaves_an_already_effective_directive_alone(engine):
    """이미 효력이 시작된 행은 예약이 아니라 **일어난 일**이다 — 접으면 이력이 사라진다."""
    repo = _repo(engine)
    base = _db_now(engine)
    repo.schedule(zone_id=ZONE_ID, rows=[_directive(OperationMode.MANUAL, base - timedelta(hours=1))])

    repo.schedule(zone_id=ZONE_ID, rows=[_directive(OperationMode.AUTO, base + timedelta(hours=1))])

    stored = _rows(engine)
    assert [row[2] for row in stored] == [None, None], "지난 지시가 접혔다 — 이력이 지워진다"


def test_scheduling_an_empty_list_only_cancels(engine):
    """빈 목록은 *"예약 취소"* 다 — 접기는 일어나고 새 지시는 안 저장된다."""
    repo = _repo(engine)
    base = _db_now(engine)
    repo.schedule(
        zone_id=ZONE_ID,
        rows=[
            _directive(OperationMode.MANUAL, base - timedelta(hours=1)),
            _directive(OperationMode.AUTO, base + timedelta(hours=8)),
        ],
    )

    assert repo.schedule(zone_id=ZONE_ID, rows=[]) == []

    stored = _rows(engine)
    assert len(stored) == 2, "행이 새로 늘었다 — 빈 목록은 아무것도 안 저장한다"
    assert stored[0][2] is None, "지난 지시까지 접혔다"
    assert stored[1][2] is not None, "미래 예약이 안 접혔다"


def test_a_cancelled_reservation_keeps_its_first_cancellation_time(engine):
    """두 번 접어도 **처음 취소된 시각**이 남는다 — 그 멱등은 엔티티 전이가 진다."""
    repo = _repo(engine)
    repo.schedule(
        zone_id=ZONE_ID, rows=[_directive(OperationMode.AUTO, _db_now(engine) + timedelta(hours=8))]
    )
    repo.schedule(zone_id=ZONE_ID, rows=[])
    first = [row[2] for row in _rows(engine)]

    repo.schedule(zone_id=ZONE_ID, rows=[])

    assert [row[2] for row in _rows(engine)] == first, "이미 취소된 행의 시각이 덮였다"


def test_schedule_returns_the_stored_rows(engine):
    """돌려주는 것은 입력 목록이 아니라 저장된 행이다 — `created_at` 이 DB 것이라 되읽어야 한다."""
    repo = _repo(engine)

    saved = repo.schedule(
        zone_id=ZONE_ID,
        rows=[
            _directive(OperationMode.MANUAL, NOW),
            _directive(OperationMode.AUTO, NOW + timedelta(hours=8)),
        ],
    )

    assert [row.mode for row in saved] == [OperationMode.MANUAL, OperationMode.AUTO]
    assert [row.zone_id for row in saved] == [ZONE_ID, ZONE_ID]
    assert all(row.cancelled_at is None for row in saved)
    # 앱이 지은 `created_at`(NOW)이 아니라 DB 시계가 찍은 값이다.
    assert all(row.created_at != NOW for row in saved)


def test_the_stored_zone_axis_comes_from_the_argument(engine):
    """엔티티가 든 `zone_id` 는 저장 좌표를 안 정한다 — 한 호출이 두 존을 움직이면 안 된다."""
    repo = _repo(engine)

    saved = repo.schedule(
        zone_id=ZONE_ID,
        rows=[_directive(OperationMode.MANUAL, NOW, zone_id=OTHER_ZONE_ID)],
    )

    assert [row.zone_id for row in saved] == [ZONE_ID]
    assert len(_rows(engine, ZONE_ID)) == 1
    assert _rows(engine, OTHER_ZONE_ID) == []


def test_schedule_on_a_missing_zone_writes_nothing(engine):
    """없는 존이면 아무것도 안 쓰고 빈 목록이다 — 부재를 예외가 아니라 값으로 말한다."""
    repo = _repo(engine)
    absent = UUID("019701ce-0000-7000-8000-0000000f2bff")

    assert repo.schedule(zone_id=absent, rows=[_directive(OperationMode.MANUAL, NOW)]) == []
    assert _rows(engine, absent) == []


# ---------------------------------------------------------------------------- #
# 원자성 — 삽입이 터지면 취소까지 되감긴다                                        #
# ---------------------------------------------------------------------------- #


def test_a_failed_insert_rolls_back_the_cancellation_that_preceded_it(engine):
    """삽입이 터지면 **앞선 취소까지 되감긴다** — 둘이 한 트랜잭션이라는 증거다.

    갈려 있으면 사장님의 예약이 저장 실패 한 번에 사라진 채로 남는다. 여기서 터뜨리는 것은
    같은 `id` 두 개(PK 위반)이고, 번역 없이 그대로 나가는 것이 이 층의 계약이다.
    """
    repo = _repo(engine)
    repo.schedule(
        zone_id=ZONE_ID, rows=[_directive(OperationMode.AUTO, _db_now(engine) + timedelta(hours=8))]
    )
    collision = uuid4()

    with pytest.raises(IntegrityError):
        repo.schedule(
            zone_id=ZONE_ID,
            rows=[
                _directive(OperationMode.MANUAL, NOW, row_id=collision),
                _directive(OperationMode.MANUAL, NOW + timedelta(minutes=1), row_id=collision),
            ],
        )

    stored = _rows(engine)
    assert len(stored) == 1, "터진 삽입의 행이 남았다"
    assert stored[0][2] is None, "삽입이 터졌는데 취소만 남았다 — 예약이 사라진 채로 남는다"
