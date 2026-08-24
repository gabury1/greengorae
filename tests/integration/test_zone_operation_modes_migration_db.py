"""`zone_operation_modes` 스키마 실 DB 통합 테스트 — 마이그레이션이 실제로 세운 것을 잰다.

`20260821_0002` 가 만든 표의 **제약과 인덱스**를 재는 자리다. 단위 테스트는
`ZoneOperationModeRow` 의 `__table_args__` 선언만 볼 수 있어서 *"선언은 맞는데 DB 에는
안 섰다"* 를 원리적으로 못 가른다 — 마이그레이션과 ORM 이 각자 리터럴을 들고 있는 구조
(D25)라 둘이 갈리는 것이 바로 이 표의 실패 모드다. 로컬 Postgres 가 떠 있을 때만 실행 —
없으면 skip. 가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

이 표에서만 재야 하는 것이 넷이다.

- **`mode` CHECK 가 실제로 막는다.** 어휘의 정본은 도메인 `OperationMode` 인데 그 철자가
  대문자라, 소문자로 적힌 값이 조용히 저장되면 판정이 그 행을 못 읽는다. 창구를 안 지나는
  경로(수기 SQL·다음 판의 이관)의 마지막 그물이 여기다.
- **FK 가 `NO ACTION` 이다.** 형제 표(`zone_schedules`)의 CASCADE 와 반대다 — 모드 지시는
  이력이라 존과 함께 지우지 않는다. CASCADE 로 바뀌면 존 정리 한 번에 *"그때 사장님이
  수동으로 돌렸다"* 가 통째로 사라지고, 그 사실은 지워진 뒤에 알 수 없다.
- **조회 인덱스가 `(zone_id, effective_at DESC)` 로 선다.** 방향이 값이다 — 뒤집히면 별도
  정렬이 붙고 그때 실패 모드는 빨간불이 아니라 느려짐이라 아무도 못 본다.
- **없는 제약을 확인한다.** `actor_member_id` 에 FK 가 없고, 같은 좌표에 행이 여럿 저장된다
  (취소 → 재예약이 같은 존에 행을 쌓는 절차라 유니크가 붙으면 그 경로가 막힌다).

NOTE **`required_tables` 를 반드시 넘긴다.** 마이그레이션이 안 붙은 DB 에서 이 파일이
**조용히 skip** 되면 새 표가 검증 0 인 채로 초록이 된다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import DB_URL, make_integration_engine


# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
STORE_ID = UUID("019701ce-0000-7000-8000-0000000f0c01")
ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f0d01")

NOW = datetime(2026, 8, 21, 3, 0, tzinfo=timezone.utc)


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
        # 자식 → 부모 순서다(FK 방향이 그렇다). **모드 행을 먼저 지우는 것이 이 표에서는
        # 선택이 아니다** — FK 가 NO ACTION 이라 남아 있으면 아래 존 DELETE 가 막힌다.
        # 앞선 실패가 남긴 잔재 위에서도 픽스처가 서야 하므로 존재 여부를 안 묻고 지운다.
        conn.execute(text("delete from zone_operation_modes where zone_id = :id"), {"id": str(ZONE_ID)})
        conn.execute(text("delete from zones where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '모드 스키마 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text("insert into zones (id, store_id, name) values (:id, :store_id, '홀')"),
            {"id": str(ZONE_ID), "store_id": str(STORE_ID)},
        )


def _insert(
    conn,
    *,
    mode: str = "MANUAL",
    effective_at: datetime = NOW,
    cancelled_at: datetime | None = None,
    actor_member_id: UUID | None = None,
) -> UUID:
    row_id = uuid4()
    conn.execute(
        text(
            """
            insert into zone_operation_modes
                (id, zone_id, mode, effective_at, cancelled_at, actor_member_id)
            values (:id, :zone_id, :mode, :effective_at, :cancelled_at, :actor_member_id)
            """
        ),
        {
            "id": str(row_id),
            "zone_id": str(ZONE_ID),
            "mode": mode,
            "effective_at": effective_at,
            "cancelled_at": cancelled_at,
            "actor_member_id": None if actor_member_id is None else str(actor_member_id),
        },
    )
    return row_id


def test_table_stands_with_the_declared_columns(engine) -> None:
    """컬럼 일곱이 선언한 타입·널 허용 그대로 서 있다."""
    with engine.connect() as conn:
        columns = {
            row.column_name: (row.data_type, row.is_nullable)
            for row in conn.execute(
                text(
                    """
                    select column_name, data_type, is_nullable
                    from information_schema.columns
                    where table_schema = 'public' and table_name = 'zone_operation_modes'
                    """
                )
            )
        }

    assert columns == {
        "id": ("uuid", "NO"),
        "zone_id": ("uuid", "NO"),
        "mode": ("text", "NO"),
        # 절대 시각 셋이라 전부 오프셋을 싣는다 — 벽시계를 담는 `zone_schedules.at` 과
        # 갈리는 자리다.
        "effective_at": ("timestamp with time zone", "NO"),
        # NULL 이 "살아 있는 지시" 라 이 칸은 비어 있는 것이 정상이다.
        "cancelled_at": ("timestamp with time zone", "YES"),
        "actor_member_id": ("uuid", "YES"),
        "created_at": ("timestamp with time zone", "NO"),
    }


def test_primary_key_is_the_surrogate_id(engine) -> None:
    """PK 가 채번 `id` 하나다 — 취소가 지목할 이름이 여기서 난다.

    형제 표(`zone_schedules`)의 자연키와 갈리는 자리다. 같은 존에 같은 뜻의 행이 여러 번
    쌓이므로 좌표로는 행 하나를 못 고른다.
    """
    with engine.connect() as conn:
        key_columns = [
            row.attname
            for row in conn.execute(
                text(
                    """
                    select a.attname
                    from pg_constraint c
                    join lateral unnest(c.conkey) with ordinality as k(attnum, ord) on true
                    join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.attnum
                    where c.conname = 'pk_zone_operation_modes' and c.contype = 'p'
                    order by k.ord
                    """
                )
            )
        ]

    assert key_columns == ["id"]


@pytest.mark.parametrize("mode", ["auto", "manual", "PAUSED", ""])
def test_mode_check_rejects_anything_outside_the_vocabulary(engine, mode: str) -> None:
    """어휘 밖 값은 저장되지 못한다 — **소문자도 어휘 밖이다.**

    도메인 `OperationMode` 의 철자가 대문자라, 소문자 행이 조용히 저장되면
    `resolve_mode` 가 그 행을 못 읽는다(저장은 됐는데 판정에는 안 보이는 상태).
    """
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, mode=mode)


@pytest.mark.parametrize("mode", ["AUTO", "MANUAL"])
def test_the_two_words_of_the_vocabulary_are_accepted(engine, mode: str) -> None:
    """`AUTO` · `MANUAL` 둘은 통과한다 — CHECK 가 어휘를 통째로 막지 않는지 함께 잰다."""
    with engine.begin() as conn:
        row_id = _insert(conn, mode=mode)

    with engine.connect() as conn:
        stored = conn.execute(
            text("select mode from zone_operation_modes where id = :id"), {"id": str(row_id)}
        ).scalar_one()

    assert stored == mode


def test_a_cancelled_row_keeps_the_moment_it_was_cancelled(engine) -> None:
    """`cancelled_at` 이 값을 받고, 안 넣으면 NULL 로 남는다.

    NULL 이 *"살아 있는 지시"* 라 이 칸이 NOT NULL 로 굳으면 예약을 표현할 수 없게 된다.
    """
    cancelled = NOW + timedelta(hours=1)
    with engine.begin() as conn:
        alive_id = _insert(conn, effective_at=NOW)
        cancelled_id = _insert(conn, effective_at=NOW + timedelta(hours=8), cancelled_at=cancelled)

    with engine.connect() as conn:
        rows = {
            row.id: row.cancelled_at
            for row in conn.execute(
                text("select id, cancelled_at from zone_operation_modes where zone_id = :id"),
                {"id": str(ZONE_ID)},
            )
        }

    assert rows[alive_id] is None
    assert rows[cancelled_id] == cancelled


def test_the_same_effective_moment_can_hold_more_than_one_row(engine) -> None:
    """같은 존 같은 `effective_at` 에 행이 둘 저장된다 — 유니크를 안 걸었다.

    취소 → 재예약이 같은 존에 행을 쌓는 절차라, 여기에 유니크가 붙으면 그 경로가 막힌다.
    그 상태를 막는 것은 스키마가 아니라 창구다(새 예약은 살아 있는 미래 행을 먼저 취소한다.
    `zone_mode_service.resolve_mode` 도 같은 이유로 *"동시각 둘 중 어느 것"* 을 정하지
    않는다).
    """
    with engine.begin() as conn:
        _insert(conn, mode="MANUAL", effective_at=NOW)
        _insert(conn, mode="AUTO", effective_at=NOW)

    with engine.connect() as conn:
        count = conn.execute(
            text("select count(*) from zone_operation_modes where zone_id = :id"),
            {"id": str(ZONE_ID)},
        ).scalar_one()

    assert count == 2


def test_an_unknown_actor_is_accepted_because_that_column_has_no_foreign_key(engine) -> None:
    """`actor_member_id` 에 FK 가 없다 — 회원 표를 안 가리키는 스탬프 칸이다.

    FK 가 붙으면 회원 정리가 이 표에 막히거나 지시가 함께 지워진다. 그 관계를 여기서 세우지
    않는 것이 선언이므로, 없는 것을 없다고 재 둔다.
    """
    with engine.begin() as conn:
        row_id = _insert(conn, actor_member_id=uuid4())

    with engine.connect() as conn:
        stored = conn.execute(
            text("select actor_member_id from zone_operation_modes where id = :id"),
            {"id": str(row_id)},
        ).scalar_one()

    assert stored is not None


def test_the_lookup_index_stands_on_zone_and_newest_effective_first(engine) -> None:
    """`(zone_id, effective_at DESC)` 인덱스가 그 **방향까지** 서 있다.

    판정 질의가 존별 *"앞선 마지막 지시"* 라 방향이 뒤집히면 별도 정렬이 붙는다.
    """
    with engine.connect() as conn:
        indexdef = conn.execute(
            text(
                """
                select indexdef from pg_indexes
                where schemaname = 'public'
                  and tablename = 'zone_operation_modes'
                  and indexname = 'ix_zone_operation_modes_zone_effective'
                """
            )
        ).scalar_one()

    assert "(zone_id, effective_at DESC)" in indexdef


def test_deleting_the_zone_is_blocked_while_a_mode_row_points_at_it(engine) -> None:
    """FK 가 `NO ACTION` 이다 — 지시가 남은 채로는 존 DELETE 가 나가지 못한다.

    시간표(CASCADE)와 반대다. 모드 지시는 이력이라 존 정리에 딸려 지워지면 안 되고, 그
    대신 **존 삭제 슬롯이 이 귀속을 먼저 풀어야 한다**(F1 항목). 그 슬롯이 이 표를 모르는
    동안 존 삭제 창구는 IntegrityError 로 번역 없는 500 을 낸다 — 이 테스트가 그 사실을
    못박아, 슬롯이 고쳐지기 전에 CASCADE 로 도망가는 길을 막는다.
    """
    with engine.begin() as conn:
        _insert(conn)

    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text("delete from zones where id = :id"), {"id": str(ZONE_ID)})

    with engine.connect() as conn:
        remaining = conn.execute(
            text("select count(*) from zone_operation_modes where zone_id = :id"),
            {"id": str(ZONE_ID)},
        ).scalar_one()

    assert remaining == 1
