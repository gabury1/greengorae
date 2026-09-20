"""`zone_schedules` 스키마 실 DB 통합 테스트 — 마이그레이션이 실제로 세운 것을 잰다.

`20260821_0001` 이 만든 표와 그 뒤에 붙은 칸(`20260915_0002` 의 `memo`·`20260920_0001` 의
`kind`)의 **제약**을 재는 자리다. 단위 테스트는 `ZoneScheduleRow` 의
`__table_args__` 선언만 볼 수 있어서 *"선언은 맞는데 DB 에는 안 섰다"* 를 원리적으로 못
가른다 — 마이그레이션과 ORM 이 각자 리터럴을 들고 있는 구조(D25)라 둘이 갈리는 것이 바로
이 표의 실패 모드다. 로컬 Postgres 가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

이 표에서만 재야 하는 것이 여섯이다.

- **PK 가 자연키다.** `(zone_id, iso_weekday, at)` 에 채번 `id` 가 없다. 같은 좌표에 두
  값이 못 생기는 것을 산문이 아니라 이 제약이 막는다.
- **CHECK 둘이 실제로 막는다.** 요일 1~7 · 온도 18~30. 도메인도 같은 범위를 재지만
  이관·수기 SQL 처럼 도메인을 안 지나는 경로가 있고, 그 경로의 마지막 그물이 여기다.
- **`setpoint_c IS NULL` 이 통과한다.** 끄기 전환점이라 NULL 이 정상값이다 — 온도 CHECK 가
  `IS NULL OR` 를 잃으면 시간표에 "끄기" 를 적을 수 없게 되는데, 그 회귀는 값을 넣어 봐야
  드러난다.
- **`kind` 이 `setpoint_c` 와 어긋나면 CHECK(`ck_zone_schedules_kind_value`)가 막는다.**
  `SETPOINT` 인데 온도가 없거나 `OFF` 인데 온도가 있는 조합은 저장되지 못한다 — 도메인이
  같은 짝을 재지만(`ZoneSchedule.kind`), 이관·수기 SQL 은 도메인을 안 지난다(`20260920_0001`).
- **메모 칸이 nullable text 이고 길이 CHECK 이 막는다.** 상한을 `varchar(n)` 이 아니라 CHECK
  으로 재기로 했으므로(`20260915_0002`), 그 CHECK 이 안 서면 아무 길이나 들어간다 — 타입만
  보는 눈에는 안 보이는 자리다.
- **FK 가 CASCADE 다.** 존을 지우면 시간표가 함께 사라진다 — 이 사실 위에서
  `postgres_zone_repository.delete` 가 이 표를 안 건드리기로 돼 있어서, CASCADE 가
  NO ACTION 으로 바뀌면 그 슬롯이 IntegrityError 로 번역 없는 500 이 된다.

NOTE **`required_tables` 를 반드시 넘긴다.** 마이그레이션이 안 붙은 DB 에서 이 파일이
**조용히 skip** 되면 새 표가 검증 0 인 채로 초록이 된다.
"""

from __future__ import annotations

from datetime import time
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import DB_URL, make_integration_engine


# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
STORE_ID = UUID("019701ce-0000-7000-8000-0000000f0a01")
ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f0b01")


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
        # 자식 → 부모 순서다(FK 방향이 그렇다). 앞선 실패가 남긴 잔재 위에서도 픽스처가
        # 서야 하므로 존재 여부를 안 묻고 지운다.
        conn.execute(text("delete from zones where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '시간표 스키마 매장', '주소', '지역', 'CAFE', 'ACTIVE')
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
    iso_weekday: int,
    at: time,
    setpoint_c: int | None,
    memo: str | None = None,
    *,
    kind: str | None = None,
) -> None:
    """`kind` 는 안 주면 `setpoint_c` 에서 계산한다 — 기존 호출부가 두 값을 어긋나게 만들
    수 없다. `ck_zone_schedules_kind_value` 자체를 재는 테스트만 명시로 어긋난 값을 준다."""
    if kind is None:
        kind = "OFF" if setpoint_c is None else "SETPOINT"
    conn.execute(
        text(
            """
            insert into zone_schedules (zone_id, iso_weekday, at, setpoint_c, memo, kind)
            values (:zone_id, :iso_weekday, :at, :setpoint_c, :memo, :kind)
            """
        ),
        {
            "zone_id": str(ZONE_ID),
            "iso_weekday": iso_weekday,
            "at": at,
            "setpoint_c": setpoint_c,
            "memo": memo,
            "kind": kind,
        },
    )


def test_table_stands_with_the_declared_columns(engine) -> None:
    """컬럼 일곱이 선언한 타입·널 허용 그대로 서 있다 — 그리고 채번 `id` 가 없다."""
    with engine.connect() as conn:
        columns = {
            row.column_name: (row.data_type, row.is_nullable)
            for row in conn.execute(
                text(
                    """
                    select column_name, data_type, is_nullable
                    from information_schema.columns
                    where table_schema = 'public' and table_name = 'zone_schedules'
                    """
                )
            )
        }

    assert columns == {
        "zone_id": ("uuid", "NO"),
        "iso_weekday": ("smallint", "NO"),
        # 벽시계 시각이라 시간대를 안 붙인다.
        "at": ("time without time zone", "NO"),
        # 끄기를 담아야 하므로 NULL 을 받는다.
        "setpoint_c": ("smallint", "YES"),
        # 안 적은 전환점이 정상이라 NULL 을 받고, 길이 상한은 타입이 아니라 CHECK 이 잰다.
        "memo": ("text", "YES"),
        "updated_at": ("timestamp with time zone", "NO"),
        # `setpoint_c` 가 못 가르는 것을 명시로 적는 칸이라 NOT NULL 이다(`20260920_0001`).
        "kind": ("text", "NO"),
    }


def test_primary_key_is_the_natural_coordinate(engine) -> None:
    """PK 가 `(zone_id, iso_weekday, at)` 이고 그 **순서**까지 같다.

    순서가 값이다 — 조회가 `(zone_id, iso_weekday)` 앞머리 탐색이라 뒤집히면 그 탐색이
    사라지고, 그때 실패 모드는 "빨간불"이 아니라 "느려짐" 이라 아무도 못 본다.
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
                    where c.conname = 'pk_zone_schedules' and c.contype = 'p'
                    order by k.ord
                    """
                )
            )
        ]

    assert key_columns == ["zone_id", "iso_weekday", "at"]


def test_the_same_coordinate_cannot_hold_two_values(engine) -> None:
    """같은 (존, 요일, 시각)에 전환점 둘 — PK 가 막는다."""
    with engine.begin() as conn:
        _insert(conn, 1, time(7, 0), 23)

    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, 1, time(7, 0), 24)


@pytest.mark.parametrize("iso_weekday", [0, 8, -1])
def test_weekday_check_rejects_values_outside_one_to_seven(engine, iso_weekday: int) -> None:
    """요일은 1=월 … 7=일 뿐이다 — `dow`(0=일) 규약이 섞여 들어오는 자리를 여기서 막는다."""
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, iso_weekday, time(7, 0), 23)


@pytest.mark.parametrize("setpoint_c", [17, 31])
def test_temperature_check_rejects_values_outside_the_safe_range(engine, setpoint_c: int) -> None:
    """사장님이 고를 수 있는 범위 18~30 밖은 저장되지 못한다.

    도메인 `ZoneSchedule` 이 같은 범위를 재지만, 이관처럼 도메인을 안 지나는 경로가 있다.
    """
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, 1, time(7, 0), setpoint_c)


@pytest.mark.parametrize("setpoint_c", [18, 30, None])
def test_the_range_edges_and_off_are_accepted(engine, setpoint_c: int | None) -> None:
    """경계 둘은 통과하고, **NULL 은 끄기라 통과한다.**

    온도 CHECK 가 `IS NULL OR` 를 잃으면 시간표에 끄기를 적을 수 없게 되는데, 그 회귀는
    거절만 재는 테스트로는 안 보인다.
    """
    with engine.begin() as conn:
        _insert(conn, 1, time(20, 0), setpoint_c)

    with engine.connect() as conn:
        stored = conn.execute(
            text(
                """
                select setpoint_c from zone_schedules
                where zone_id = :zone_id and iso_weekday = 1 and at = :at
                """
            ),
            {"zone_id": str(ZONE_ID), "at": time(20, 0)},
        ).scalar_one()

    assert stored == setpoint_c


def test_kind_check_rejects_setpoint_without_a_temperature(engine) -> None:
    """`SETPOINT` 인데 `setpoint_c` 가 없으면 — 그 온도로 켤 값 자체가 없다."""
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, 1, time(7, 0), None, kind="SETPOINT")


def test_kind_check_rejects_off_with_a_temperature(engine) -> None:
    """`OFF` 인데 `setpoint_c` 가 있으면 — 꺼진 구간에 온도가 실려 있다는 뜻이 안 선다."""
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, 1, time(7, 0), 23, kind="OFF")


@pytest.mark.parametrize("kind,setpoint_c", [("SETPOINT", 23), ("OFF", None)])
def test_kind_check_accepts_the_matching_pairs(engine, kind: str, setpoint_c: int | None) -> None:
    """짝이 맞는 둘은 통과한다 — 이번 판(S1)이 다루는 값 전부다."""
    with engine.begin() as conn:
        _insert(conn, 1, time(22, 0), setpoint_c, kind=kind)

    with engine.connect() as conn:
        stored = conn.execute(
            text(
                """
                select kind, setpoint_c from zone_schedules
                where zone_id = :zone_id and iso_weekday = 1 and at = :at
                """
            ),
            {"zone_id": str(ZONE_ID), "at": time(22, 0)},
        ).one()

    assert (stored.kind, stored.setpoint_c) == (kind, setpoint_c)


def test_kind_rejects_rule_because_s1_only_has_two_members(engine) -> None:
    """래칫: `RULE` 은 S3 가 여는 값이다 — 지금은 CHECK 가 거절한다.

    이 테스트가 빨개지는 날이 S3 착수일이다. CHECK(`ck_zone_schedules_kind` ·
    `ck_zone_schedules_kind_value`)를 세 갈래로 넓히는 커밋은 반드시 이 테스트를
    건드리게 되고, 그 사람이 저장소 복원 매핑
    (`PostgresZoneScheduleRepository._schedule`)도 함께 열게 만드는 것이 이 테스트의
    존재 이유다 — 이 커밋 전까지 `tests/` 전체에 `RULE` 문자열이 0건이라 그 자리가
    그물 없이 비어 있었다.
    """
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, 1, time(23, 0), None, kind="RULE")


def test_kind_column_rejects_null(engine) -> None:
    """`kind` 는 NOT NULL 이다 — 옛 행을 백필한 마이그레이션(`20260920_0001`) 뒤로는
    `setpoint_c` 만 보내고 `kind` 를 빠뜨리는 경로가 있으면 안 된다.

    `_insert()` 는 안 주면 계산해서 채우므로, 진짜 NULL 을 보내려면 문장을 직접 쓴다.
    """
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    insert into zone_schedules (zone_id, iso_weekday, at, setpoint_c, kind)
                    values (:zone_id, 1, :at, 23, NULL)
                    """
                ),
                {"zone_id": str(ZONE_ID), "at": time(7, 0)},
            )


def test_the_memo_check_rejects_a_string_over_the_cap(engine) -> None:
    """상한(200자)을 한 글자라도 넘으면 저장되지 못한다.

    도메인 `ZoneSchedule` 이 같은 상한을 재지만, 이관처럼 도메인을 안 지나는 경로가 있다.
    """
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, 1, time(7, 0), 23, "가" * 201)


@pytest.mark.parametrize("memo", ["가" * 200, "", None])
def test_the_memo_cap_edge_and_absence_are_accepted(engine, memo: str | None) -> None:
    """경계 길이와 빈 문자열은 통과하고, **NULL 은 안 적었다라 통과한다.**

    메모 CHECK 이 `IS NULL OR` 를 잃으면 메모를 안 적은 전환점이 아예 저장되지 못하는데,
    그 회귀는 거절만 재는 테스트로는 안 보인다(그리고 그 전환점이 이 표의 대부분이다).
    """
    with engine.begin() as conn:
        _insert(conn, 1, time(21, 0), 23, memo)

    with engine.connect() as conn:
        stored = conn.execute(
            text(
                """
                select memo from zone_schedules
                where zone_id = :zone_id and iso_weekday = 1 and at = :at
                """
            ),
            {"zone_id": str(ZONE_ID), "at": time(21, 0)},
        ).scalar_one()

    assert stored == memo


def test_arbitrary_minutes_survive_the_round_trip(engine) -> None:
    """`06:50` 도 `07:09` 도 그대로 들어간다 — 30분 격자를 안 박은 것이 이 표의 요점이다."""
    with engine.begin() as conn:
        _insert(conn, 2, time(6, 50), 23)
        _insert(conn, 2, time(7, 9), 24)

    with engine.connect() as conn:
        rows = [
            (row.at, row.setpoint_c)
            for row in conn.execute(
                text(
                    """
                    select at, setpoint_c from zone_schedules
                    where zone_id = :zone_id and iso_weekday = 2 order by at
                    """
                ),
                {"zone_id": str(ZONE_ID)},
            )
        ]

    assert rows == [(time(6, 50), 23), (time(7, 9), 24)]


def test_deleting_the_zone_takes_the_schedule_with_it(engine) -> None:
    """CASCADE — 존이 없으면 시간표가 무의미하다.

    이 사실 위에서 `postgres_zone_repository.delete` 가 이 표를 안 건드린다. NO ACTION 으로
    바뀌면 그 슬롯이 IntegrityError 로 번역 없는 500 이 된다.
    """
    with engine.begin() as conn:
        _insert(conn, 1, time(7, 0), 23)
        _insert(conn, 1, time(20, 0), None)

    with engine.begin() as conn:
        conn.execute(text("delete from zones where id = :id"), {"id": str(ZONE_ID)})

    with engine.connect() as conn:
        remaining = conn.execute(
            text("select count(*) from zone_schedules where zone_id = :id"),
            {"id": str(ZONE_ID)},
        ).scalar_one()

    assert remaining == 0
