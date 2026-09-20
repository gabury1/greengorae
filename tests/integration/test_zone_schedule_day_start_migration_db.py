"""`20260916_0001` 자정 전환점 채우기 실 DB 통합 테스트 — **행을 옮기는** 마이그레이션이다.

형제 표들(`test_zone_schedules_migration_db.py` 등)은 마이그레이션이 세운 **제약**을 재는데,
이 판은 세운 것이 제약이 아니라 **행**이다. 그래서 재는 방법이 다르다 — 이미 적용된 DB 를
들여다보는 것만으로는 *"시간표가 비어 있던 존에 일곱 행이 섰나"* 도 *"이미 있던 자정 값을
안 건드렸나"* 도 못 가른다. 적용 뒤의 모습은 두 갈래가 똑같이 생겼기 때문이다.

그래서 여기서는 **존을 새로 심고 마이그레이션의 INSERT 문을 그대로 다시 돌린다.** 그 문장은
마이그레이션 모듈의 `BACKFILL_SQL` 에서 가져온다 — 여기 베껴 적으면 사본이 두 벌째 정본이
되어, 문장을 고치는 날 이 표가 옛 문장을 재면서 초록으로 남는다.

**돌린 뒤 되감는다.** 그 INSERT 는 `zones` 전량이 대상이라, 커밋하면 같은 DB 를 쓰는 형제
통합 테스트의 존에도 일곱 행이 선다(`tests/integration/conftest.py` 의 `DB_URL` 주석 —
병렬의 실제 경계는 DB 다). 판정은 트랜잭션 안에서 끝내고 롤백한다.

여기서 재는 것이 넷이다.

- **시간표가 아예 없던 존에 일곱 행이 선다.** 이 존이야말로 자정 판정에 걸리던 존이라,
  `zone_schedules` 를 훑는 문장으로 잘못 쓰면 정확히 이 갈래가 빠진다.
- **값이 끄기(`setpoint_c IS NULL`)다.** 지금 코드가 자정에 내리던 판정과 같은 값이어야
  채우는 것 자체로 어느 존의 동작도 안 바뀐다.
- **이미 있던 자정 전환점은 안 건드린다.** 점주가 그 칸을 켜기로 정해 뒀으면 그 값이 남아야
  한다 — 덮으면 사람이 고른 값이 조용히 끄기가 된다.
- **몇 번 돌려도 같다**(`ON CONFLICT DO NOTHING`).

로컬 Postgres 가 떠 있을 때만 실행하고, 없으면 skip 한다. 가드 계약(스킵·실패 조건)은
`tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

import importlib.util
from datetime import time
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import text

from tests.integration.conftest import DB_URL, make_integration_engine


def _backfill_sql() -> str:
    """마이그레이션이 실제로 발행하는 INSERT 문 — 파일 경로로 실어 온다.

    모듈 이름이 숫자로 시작해 `import` 문으로는 못 부른다. `migrations/versions/` 는
    패키지도 아니라 경로로 여는 것이 유일한 길이고, 그 대신 문장이 한 벌로 남는다.
    """
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions"
    path = path / "20260916_0001_seed_zone_schedule_day_start.py"
    spec = importlib.util.spec_from_file_location("migration_20260916_0001", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.BACKFILL_SQL


# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다.
STORE_ID = UUID("019701ce-0000-7000-8000-0000000f0d01")
EMPTY_ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f0d02")
FILLED_ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f0d03")
OWNED_MIDNIGHT_ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f0d04")

MONDAY, TUESDAY = 1, 2
MIDNIGHT = time(0, 0)


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL,
        required_tables={"zone_schedules": "20260821_0001_add_zone_schedules"},
    )
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        # `zone_schedules` 는 존 삭제에 CASCADE 로 딸려 간다 — 자식을 따로 안 지운다.
        conn.execute(text("delete from zones where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _seed(engine) -> None:
    """존 셋 — 시간표가 아예 없는 존 · 있는데 자정이 없는 존 · 자정을 사람이 정해 둔 존."""
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '자정 채우기 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        for zone_id, name in (
            (EMPTY_ZONE_ID, "시간표 없는 존"),
            (FILLED_ZONE_ID, "자정 없는 존"),
            (OWNED_MIDNIGHT_ZONE_ID, "자정을 정해 둔 존"),
        ):
            conn.execute(
                text("insert into zones (id, store_id, name) values (:id, :store_id, :name)"),
                {"id": str(zone_id), "store_id": str(STORE_ID), "name": name},
            )
        _insert(conn, FILLED_ZONE_ID, MONDAY, time(7, 0), 23)
        _insert(conn, FILLED_ZONE_ID, MONDAY, time(20, 0), None)
        # 점주가 이 존의 화요일 자정을 켜기로 정해 뒀다 — 24시간 영업이 이 모양이다.
        _insert(conn, OWNED_MIDNIGHT_ZONE_ID, TUESDAY, MIDNIGHT, 24)
        _insert(conn, OWNED_MIDNIGHT_ZONE_ID, MONDAY, time(7, 0), 23)


def _insert(conn, zone_id: UUID, iso_weekday: int, at: time, setpoint_c: int | None) -> None:
    # `kind` 은 `20260920_0001` 이 세운 NOT NULL 칼럼이다 — 이 파일이 재는 것(자정 백필)과
    # 무관해 `setpoint_c` 에서 그대로 계산해서 채운다(`ZoneSchedule.kind` 와 같은 규칙).
    kind = "OFF" if setpoint_c is None else "SETPOINT"
    conn.execute(
        text(
            """
            insert into zone_schedules (zone_id, iso_weekday, at, setpoint_c, kind)
            values (:zone_id, :iso_weekday, :at, :setpoint_c, :kind)
            """
        ),
        {
            "zone_id": str(zone_id),
            "iso_weekday": iso_weekday,
            "at": at,
            "setpoint_c": setpoint_c,
            "kind": kind,
        },
    )


def _rows(conn, zone_id: UUID) -> list[tuple[int, time, int | None]]:
    return [
        (row.iso_weekday, row.at, row.setpoint_c)
        for row in conn.execute(
            text(
                """
                select iso_weekday, at, setpoint_c from zone_schedules
                 where zone_id = :zone_id order by iso_weekday, at
                """
            ),
            {"zone_id": str(zone_id)},
        )
    ]


@pytest.fixture()
def backfilled(engine):
    """마이그레이션 문장을 한 번 돌린 연결 — 판정이 끝나면 통째로 되감는다.

    `BACKFILL_SQL` 은 `kind` 가 아직 없던 `20260916_0001` 시점의 문장 그대로라 `kind` 를
    안 싣는다(그 자리에 손대면 그 리비전에서 실제로 도는 문장이 달라진다 — 옛 마이그레이션은
    안 고친다). 이 DB 는 이미 `20260920_0001` 을 지나 `kind` 가 NOT NULL 이므로, 재생하는
    동안만 컬럼 기본값을 세운다 — 이 문장이 세우는 값은 언제나 `setpoint_c IS NULL`(자정
    기본 끄기)이므로 `'OFF'` 가 정확한 값이다. 트랜잭션째 되감으므로 이 기본값도 함께
    사라진다.
    """
    with engine.connect() as conn:
        transaction = conn.begin()
        conn.execute(text("ALTER TABLE zone_schedules ALTER COLUMN kind SET DEFAULT 'OFF'"))
        conn.execute(text(_backfill_sql()))
        yield conn
        transaction.rollback()


def test_the_empty_zone_gets_all_seven_weekdays(backfilled) -> None:
    """시간표가 아예 없던 존이 이 판의 과녁이다 — 자정 판정에 걸리던 것이 이 존이다."""
    assert _rows(backfilled, EMPTY_ZONE_ID) == [(day, MIDNIGHT, None) for day in range(1, 8)]


def test_the_seeded_switch_is_off(backfilled) -> None:
    """끄기로 박아야 채우는 것 자체로는 어느 존의 동작도 안 바뀐다."""
    stored = _rows(backfilled, EMPTY_ZONE_ID)

    assert {setpoint_c for _, _, setpoint_c in stored} == {None}


def test_the_existing_switches_survive(backfilled) -> None:
    """자정이 아닌 전환점은 그대로다 — 채우는 문장이 남의 칸을 건드리면 안 된다."""
    stored = _rows(backfilled, FILLED_ZONE_ID)

    assert (MONDAY, time(7, 0), 23) in stored
    assert (MONDAY, time(20, 0), None) in stored
    assert len(stored) == 9  # 있던 둘 + 자정 일곱


def test_the_owner_set_midnight_is_left_alone(backfilled) -> None:
    """**덮으면 사람이 고른 값이 조용히 끄기가 된다.** `ON CONFLICT DO NOTHING` 이 그 자리다."""
    stored = _rows(backfilled, OWNED_MIDNIGHT_ZONE_ID)

    assert (TUESDAY, MIDNIGHT, 24) in stored
    # 나머지 여섯 요일만 새로 섰다 — 자정 칸은 일곱이고 그중 켜기가 하나다.
    midnights = [row for row in stored if row[1] == MIDNIGHT]
    assert len(midnights) == 7
    assert [setpoint_c for _, _, setpoint_c in midnights if setpoint_c is not None] == [24]


def test_running_it_again_changes_nothing(backfilled) -> None:
    """멱등이다 — 다시 돌려도 행이 늘지 않는다(PK 충돌로 터지지도 않는다)."""
    before = _rows(backfilled, OWNED_MIDNIGHT_ZONE_ID)

    backfilled.execute(text(_backfill_sql()))

    assert _rows(backfilled, OWNED_MIDNIGHT_ZONE_ID) == before
