"""`zone_schedule_changes` 스키마 실 DB 통합 테스트 — 마이그레이션이 실제로 세운 것을 잰다.

`20260821_0003` 이 만든 표의 **제약과 인덱스**를 재는 자리다(`cause` 어휘 CHECK 의 현재
정의는 `20260914_0001` 이 세운다). 단위 테스트는
`ZoneScheduleChangeRow` 의 `__table_args__` 선언만 볼 수 있어서 *"선언은 맞는데 DB 에는
안 섰다"* 를 원리적으로 못 가른다 — 마이그레이션과 ORM 이 각자 리터럴을 들고 있는 구조
(D25)라 둘이 갈리는 것이 바로 이 표의 실패 모드다. 로컬 Postgres 가 떠 있을 때만 실행 —
없으면 skip. 가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

이 표에서만 재야 하는 것이 여섯이다.

- **좌표가 FK 가 아니다.** `(iso_weekday, at)` 은 값 복사라, 시간표 행이 통째로 지워져도
  이력이 남아야 한다. 참조로 걸린 날 증상은 저장 실패가 아니라 **조용한 소실**이라 —
  다음 저장의 DELETE 에 이력이 딸려 간다 — 실제로 지우고 남는지를 여기서 잰다.
- **좌표가 전·후 두 벌이고 CHECK 셋이 그 모양을 지킨다**(2026-08-24). 한 벌은 요일과
  시각이 함께 있거나 함께 없고(`..._coordinate_pair`), 양쪽이 다 비면 안 되며
  (`..._coordinate_present`), 요일은 양쪽 각각 1~7 이다(`..._weekday`). 반쪽만 든 행은
  좌표가 아니라 파편이라 되돌리기가 무엇을 되세울지 못 정한다 — 그 행이 저장되는 순간의
  증상은 저장 실패가 아니라 **되돌릴 수 없는 이력**이다.
- **FK 셋의 성질이 서로 다르다.** 매장은 CASCADE(딸려 지워진다), 존은 NO ACTION(존 삭제를
  막는다), 회원은 FK 가 **있다**(형제 표 `zone_operation_modes` 와 갈리는 자리다 — 그쪽은
  없다). 셋을 한 잣대로 안 맞춘 것이 결정이므로 셋 다 명시로 잰다.
- **어휘 CHECK 둘이 실제로 막는다.** 정본이 대문자 enum 이라 소문자 값이 조용히 저장되면
  판정과 추적 목록이 그 행을 못 읽는다. 창구를 안 지나는 경로(수기 SQL·다음 이관)의
  마지막 그물이 여기다.
- **온도 두 칸에는 CHECK 가 없다.** `zone_schedules.setpoint_c` 와 갈리는 자리이고 **없는
  것이 결정**이다 — 안전 범위가 좁아지면 범위 밖 옛 값을 든 이력이 통째로 못 읽히게 되고,
  그때 잃는 것은 되돌릴 값 그 자체다. 없는 제약은 없다고 재 둔다.
- **조회 인덱스가 `(zone_id, created_at DESC)` 로 선다.** 방향이 값이다 — 뒤집히면 되돌리기가
  그 존의 **첫** 묶음을 고른다.

NOTE **`required_tables` 를 반드시 넘긴다.** 마이그레이션이 안 붙은 DB 에서 이 파일이
**조용히 skip** 되면 새 표가 검증 0 인 채로 초록이 된다.
"""

from __future__ import annotations

from datetime import datetime, time, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import DB_URL, make_integration_engine


# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
STORE_ID = UUID("019701ce-0000-7000-8000-0000000f0e01")
ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f0e02")
MEMBER_ID = UUID("019701ce-0000-7000-8000-0000000f0e03")

AT = time(7, 0)
NOW = datetime(2026, 8, 21, 3, 0, tzinfo=timezone.utc)

# 좌표 한 벌 — `(ISO 요일, 시각)`. 도메인 `schedule_change.Coordinate` 와 같은 모양이다.
Coordinate = tuple[int, time]


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL,
        required_tables={"zone_schedule_changes": "20260821_0003_add_zone_schedule_changes"},
    )
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        # 자식 → 부모 순서다(FK 방향이 그렇다). **이력 행을 먼저 지우는 것이 이 표에서는
        # 선택이 아니다** — 존 FK 가 NO ACTION 이라 남아 있으면 아래 존 DELETE 가 막힌다.
        # 앞선 실패가 남긴 잔재 위에서도 픽스처가 서야 하므로 존재 여부를 안 묻고 지운다.
        conn.execute(text("delete from zone_schedule_changes where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from zone_schedules where zone_id = :id"), {"id": str(ZONE_ID)})
        conn.execute(text("delete from zones where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from members where id = :id"), {"id": str(MEMBER_ID)})


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '이력 스키마 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text("insert into zones (id, store_id, name) values (:id, :store_id, '홀')"),
            {"id": str(ZONE_ID), "store_id": str(STORE_ID)},
        )
        conn.execute(
            text(
                """
                insert into members (id, name, oauth_provider, oauth_subject, status)
                values (:id, '이력 스키마 회원', 'google', :subject, 'active')
                """
            ),
            {"id": str(MEMBER_ID), "subject": f"zone-schedule-change:{MEMBER_ID}"},
        )


def _insert_columns(
    conn,
    *,
    zone_id: UUID | None = ZONE_ID,
    before_iso_weekday: int | None = 1,
    before_at: time | None = AT,
    after_iso_weekday: int | None = 1,
    after_at: time | None = AT,
    kind: str = "UPDATED",
    before_c: int | None = 23,
    after_c: int | None = 24,
    cause: str = "FEEDBACK",
    actor_member_id: UUID | None = MEMBER_ID,
    group_id: UUID | None = None,
) -> UUID:
    """좌표 네 칸을 **낱개로** 넣는다 — CHECK 가 막아야 하는 모양을 지어내는 자리 전용.

    NOTE 성한 행을 심는 자리는 `_insert` 를 쓴다. 좌표를 한 벌씩 받는 그쪽이 반쪽짜리
    좌표를 애초에 못 만들어, *"막히는가"* 를 재는 테스트와 *"저장되는가"* 를 재는 테스트가
    같은 헬퍼로 섞이지 않는다.
    """
    row_id = uuid4()
    conn.execute(
        text(
            """
            insert into zone_schedule_changes
                (id, group_id, store_id, zone_id,
                 before_iso_weekday, before_at, after_iso_weekday, after_at, kind,
                 before_c, after_c, cause, actor_member_id)
            values (:id, :group_id, :store_id, :zone_id,
                    :before_iso_weekday, :before_at, :after_iso_weekday, :after_at, :kind,
                    :before_c, :after_c, :cause, :actor_member_id)
            """
        ),
        {
            "id": str(row_id),
            "group_id": str(group_id or uuid4()),
            "store_id": str(STORE_ID),
            "zone_id": None if zone_id is None else str(zone_id),
            "before_iso_weekday": before_iso_weekday,
            "before_at": before_at,
            "after_iso_weekday": after_iso_weekday,
            "after_at": after_at,
            "kind": kind,
            "before_c": before_c,
            "after_c": after_c,
            "cause": cause,
            "actor_member_id": None if actor_member_id is None else str(actor_member_id),
        },
    )
    return row_id


def _insert(
    conn,
    *,
    before: Coordinate | None = (1, AT),
    after: Coordinate | None = (1, AT),
    **columns,
) -> UUID:
    """이력 한 줄을 심는다 — 좌표는 `(요일, 시각)` **한 벌씩** 받는다.

    한 벌이 통째로 `None` 인 것이 생성(`before` 없음)·삭제(`after` 없음)이고, 두 벌이
    있고 다른 것이 이동이다. 네 칸을 따로 받으면 이 헬퍼가 저장 CHECK 에 막히는 반쪽짜리
    좌표를 지어낼 수 있어, 그 모양은 `_insert_columns` 로만 만든다.
    """
    before_iso_weekday, before_at = before if before is not None else (None, None)
    after_iso_weekday, after_at = after if after is not None else (None, None)
    return _insert_columns(
        conn,
        before_iso_weekday=before_iso_weekday,
        before_at=before_at,
        after_iso_weekday=after_iso_weekday,
        after_at=after_at,
        **columns,
    )


def test_table_stands_with_the_declared_columns(engine) -> None:
    """컬럼 열넷이 선언한 타입·널 허용 그대로 서 있다."""
    with engine.connect() as conn:
        columns = {
            row.column_name: (row.data_type, row.is_nullable)
            for row in conn.execute(
                text(
                    """
                    select column_name, data_type, is_nullable
                    from information_schema.columns
                    where table_schema = 'public' and table_name = 'zone_schedule_changes'
                    """
                )
            )
        }

    assert columns == {
        "id": ("uuid", "NO"),
        "group_id": ("uuid", "NO"),
        # 매장 귀속은 늘 남는다 — 존이 지워져도 행이 미아가 안 되는 근거다.
        "store_id": ("uuid", "NO"),
        "zone_id": ("uuid", "YES"),
        # 좌표가 전·후 두 벌이고 **네 칸 모두 nullable 이다** — 한 벌이 통째로 비는 것이
        # 생성·삭제라서다. 무엇이 함께 비어야 하는가는 CHECK 셋이 진다.
        "before_iso_weekday": ("smallint", "YES"),
        # 매장 벽시계라 오프셋이 없다 — `zone_schedules.at` 과 같은 타입이라야 좌표가 짝이다.
        "before_at": ("time without time zone", "YES"),
        "after_iso_weekday": ("smallint", "YES"),
        "after_at": ("time without time zone", "YES"),
        "kind": ("text", "NO"),
        # 끄기가 NULL 이다.
        "before_c": ("smallint", "YES"),
        "after_c": ("smallint", "YES"),
        "cause": ("text", "NO"),
        "actor_member_id": ("uuid", "YES"),
        # 절대 시각이라 오프셋을 싣는다.
        "created_at": ("timestamp with time zone", "NO"),
    }


def test_primary_key_is_the_surrogate_id(engine) -> None:
    """PK 가 채번 `id` 하나다 — 같은 좌표가 여러 번 바뀌므로 좌표로는 행을 못 고른다."""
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
                    where c.conname = 'pk_zone_schedule_changes' and c.contype = 'p'
                    order by k.ord
                    """
                )
            )
        ]

    assert key_columns == ["id"]


def test_the_same_coordinate_can_change_more_than_once(engine) -> None:
    """같은 존 같은 좌표에 행이 여럿 저장된다 — 유니크를 안 걸었다.

    23 → 24 → 23 이 정상 경로라, 여기에 유니크가 붙으면 두 번째 피드백이 저장에서 막힌다.
    """
    with engine.begin() as conn:
        _insert(conn, before_c=23, after_c=24)
        _insert(conn, before_c=24, after_c=23)

    with engine.connect() as conn:
        count = conn.execute(
            text("select count(*) from zone_schedule_changes where zone_id = :id"),
            {"id": str(ZONE_ID)},
        ).scalar_one()

    assert count == 2


@pytest.mark.parametrize("kind", ["created", "updated", "moved", "deleted", "MOVE", ""])
def test_kind_check_rejects_anything_outside_the_vocabulary(engine, kind: str) -> None:
    """어휘 밖 값은 저장되지 못한다 — **소문자도 어휘 밖이다.**

    도메인 `ScheduleChangeKind` 의 철자가 대문자라, 소문자 행이 조용히 저장되면 추적 목록이
    그 행을 못 읽는다(저장은 됐는데 화면에는 안 보이는 상태).
    """
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, kind=kind)


@pytest.mark.parametrize(
    "kind,before,after",
    [
        # 어휘 넷이 좌표 넷에서 유도되는 이름이라, 각자 자기 좌표 모양과 함께 저장한다.
        ("CREATED", None, (1, AT)),
        ("UPDATED", (1, AT), (1, AT)),
        ("MOVED", (1, AT), (3, time(6, 50))),
        ("DELETED", (1, AT), None),
    ],
)
def test_the_four_kinds_are_accepted(
    engine, kind: str, before: Coordinate | None, after: Coordinate | None
) -> None:
    """넷은 통과한다 — CHECK 가 어휘를 통째로 막지 않는지 함께 잰다.

    **`MOVED` 가 넷째다**(2026-08-24). 좌표가 두 벌이 되면서 생긴 어휘라, 이 값이 막히면
    전환점을 다른 시각으로 옮기는 편집이 이력을 아예 못 남긴다.
    """
    with engine.begin() as conn:
        row_id = _insert(conn, before=before, after=after, kind=kind)

    with engine.connect() as conn:
        stored = conn.execute(
            text("select kind from zone_schedule_changes where id = :id"), {"id": str(row_id)}
        ).scalar_one()

    assert stored == kind


@pytest.mark.parametrize("cause", ["feedback", "EXPAND", "SYSTEM", ""])
def test_cause_check_rejects_anything_outside_the_vocabulary(engine, cause: str) -> None:
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, cause=cause)


@pytest.mark.parametrize("cause", ["FEEDBACK", "FEEDBACK_EXPAND", "OPERATOR", "MIGRATION", "OWNER"])
def test_the_five_causes_are_accepted(engine, cause: str) -> None:
    """다섯이 통과한다. **`OPERATOR` 도 반드시 남는다** — 사장님 눈에는 우리가 고친 것과
    자기가 누른 것이 구분되지 않으므로 둘이 한 목록에 떠야 한다. 점주가 앱에서 고친 것은
    `OWNER` 로 따로 남아야 그 둘이 갈린다."""
    with engine.begin() as conn:
        row_id = _insert(conn, cause=cause)

    with engine.connect() as conn:
        stored = conn.execute(
            text("select cause from zone_schedule_changes where id = :id"), {"id": str(row_id)}
        ).scalar_one()

    assert stored == cause


@pytest.mark.parametrize("iso_weekday", [0, 8, -1])
@pytest.mark.parametrize("side", ["before", "after"])
def test_weekday_check_rejects_values_outside_one_to_seven(engine, side: str, iso_weekday: int) -> None:
    """ISO 요일이라 1~7 이다 — Postgres 의 `dow`(0=일)를 그대로 넣으면 여기서 막힌다.

    **양쪽을 각각 잰다.** 한 CHECK 가 두 벌을 함께 지는 모양이라(`before` 절 AND `after`
    절), 한쪽 절만 적힌 채로도 그쪽 테스트는 초록이다 — 그때 새는 것은 안 잰 쪽이다.
    """
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert_columns(conn, **{f"{side}_iso_weekday": iso_weekday})


@pytest.mark.parametrize(
    "columns",
    [
        # 요일만 든 반쪽 — 시각이 없어 되세울 좌표가 안 선다.
        {"before_at": None},
        {"after_at": None},
        # 시각만 든 반쪽 — 어느 요일의 그 시각인지가 없다.
        {"before_iso_weekday": None},
        {"after_iso_weekday": None},
    ],
)
def test_coordinate_pair_check_rejects_half_a_coordinate(engine, columns: dict) -> None:
    """좌표 한 벌은 요일과 시각이 **함께** 있거나 함께 없다.

    반쪽만 든 행은 좌표가 아니라 파편이라 되돌리기가 무엇을 되세울지 못 정한다. 증상이
    저장 실패가 아니라 *"되돌릴 수 없는 이력"* 이라 아무도 그 순간을 못 본다 — 그래서
    저장이 막는다.
    """
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert_columns(conn, **columns)


def test_coordinate_present_check_rejects_a_row_with_neither_side(engine) -> None:
    """양쪽이 다 비면 저장되지 못한다 — 아무 일도 안 일어난 이력이다.

    도메인 `kind_of` 도 같은 자리에서 `ValueError` 를 낸다(부를 이름이 없어서다). 창구를
    안 지나는 경로(수기 SQL·다음 이관)의 마지막 그물이 이 CHECK 다.
    """
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, before=None, after=None, kind="DELETED")


@pytest.mark.parametrize(
    "kind,before,after",
    [
        # 생성 — 전이 통째로 없다.
        ("CREATED", None, (1, AT)),
        # 삭제 — 후가 통째로 없다.
        ("DELETED", (1, AT), None),
    ],
)
def test_a_one_sided_coordinate_is_accepted(
    engine, kind: str, before: Coordinate | None, after: Coordinate | None
) -> None:
    """한쪽이 통째로 빈 행은 통과한다 — CHECK 둘이 그것까지 막으면 생성·삭제를 못 적는다."""
    with engine.begin() as conn:
        row_id = _insert(conn, before=before, after=after, kind=kind)

    with engine.connect() as conn:
        stored = conn.execute(
            text(
                """
                select before_iso_weekday, before_at, after_iso_weekday, after_at
                from zone_schedule_changes where id = :id
                """
            ),
            {"id": str(row_id)},
        ).one()

    assert (stored.before_iso_weekday, stored.before_at) == (before or (None, None))
    assert (stored.after_iso_weekday, stored.after_at) == (after or (None, None))


def test_a_moved_coordinate_round_trips_both_pairs(engine) -> None:
    """이동한 줄이 좌표 **네 칸을 그대로** 되돌려 준다 — *"어디서 어디로"* 가 여기 산다.

    `MOVED` 는 전·후가 둘 다 있고 서로 다른 줄이다. 네 칸 중 하나라도 저장에서 섞이면
    되돌리기가 되세울 좌표를 잘못 고르고, 그때 밀리는 것은 엉뚱한 전환점이다.
    """
    with engine.begin() as conn:
        row_id = _insert(conn, before=(1, AT), after=(3, time(6, 50)), kind="MOVED")

    with engine.connect() as conn:
        stored = conn.execute(
            text(
                """
                select before_iso_weekday, before_at, after_iso_weekday, after_at, kind
                from zone_schedule_changes where id = :id
                """
            ),
            {"id": str(row_id)},
        ).one()

    assert (stored.before_iso_weekday, stored.before_at) == (1, AT)
    assert (stored.after_iso_weekday, stored.after_at) == (3, time(6, 50))
    assert stored.kind == "MOVED"


@pytest.mark.parametrize("before_c,after_c", [(5, 40), (None, None), (0, 99)])
def test_the_temperature_columns_have_no_range_check(engine, before_c, after_c) -> None:
    """안전 범위 밖 값도 저장된다 — **없는 것이 결정이다**(`zone_schedules` 와 갈리는 자리).

    범위를 걸면 안전 범위가 나중에 좁아졌을 때 범위 밖 옛 값을 든 이력이 통째로 못 읽히게
    되고, 그때 잃는 것은 되돌릴 값 그 자체다. `NULL` 둘은 *"끄기에서 끄기로"* 가 아니라
    `kind` 와 함께 읽어야 뜻이 서는 자리다.
    """
    with engine.begin() as conn:
        row_id = _insert(conn, before_c=before_c, after_c=after_c)

    with engine.connect() as conn:
        stored = conn.execute(
            text("select before_c, after_c from zone_schedule_changes where id = :id"),
            {"id": str(row_id)},
        ).one()

    assert (stored.before_c, stored.after_c) == (before_c, after_c)


def test_the_coordinate_is_a_copy_not_a_reference(engine) -> None:
    """시간표 행이 지워져도 이력의 좌표는 그대로 남는다 — FK 가 아니라 값이라서다.

    전환점은 하드 삭제되고 좌표째 옮겨 다닌다. 좌표가 참조였다면 지운 전환점의 이력이 그
    DELETE 에 딸려 사라지거나 그 DELETE 자체를 막았을 것이다.
    """
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into zone_schedules (zone_id, iso_weekday, at, setpoint_c, kind)
                values (:zone_id, :iso_weekday, :at, 23, 'SETPOINT')
                """
            ),
            {"zone_id": str(ZONE_ID), "iso_weekday": 1, "at": AT},
        )
        row_id = _insert(conn, before=(1, AT), after=(1, AT))

    # 삭제 슬롯이 하는 그대로 — 그 전환점을 지운다(여기서는 존 전량이 대상이다).
    with engine.begin() as conn:
        conn.execute(text("delete from zone_schedules where zone_id = :id"), {"id": str(ZONE_ID)})

    with engine.connect() as conn:
        stored = conn.execute(
            text(
                """
                select before_iso_weekday, before_at, after_iso_weekday, after_at
                from zone_schedule_changes where id = :id
                """
            ),
            {"id": str(row_id)},
        ).one()

    assert (stored.before_iso_weekday, stored.before_at) == (1, AT)
    assert (stored.after_iso_weekday, stored.after_at) == (1, AT)


def test_deleting_the_zone_is_blocked_while_a_history_row_points_at_it(engine) -> None:
    """존 FK 가 `NO ACTION` 이다 — 이력이 남은 채로는 존 DELETE 가 나가지 못한다.

    시간표(CASCADE)와 반대다. 이력은 존을 정리한다고 딸려 지워지면 안 되고, 그 대신
    **존 삭제 슬롯이 이 귀속을 먼저 풀어야 한다**(F1 항목). 그 슬롯이 이 표를 모르는 동안
    존 삭제 창구는 IntegrityError 로 번역 없는 500 을 낸다 — 이 테스트가 그 사실을 못박아,
    슬롯이 고쳐지기 전에 CASCADE 로 도망가는 길을 막는다.
    """
    with engine.begin() as conn:
        _insert(conn)

    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(text("delete from zones where id = :id"), {"id": str(ZONE_ID)})

    with engine.connect() as conn:
        remaining = conn.execute(
            text("select count(*) from zone_schedule_changes where zone_id = :id"),
            {"id": str(ZONE_ID)},
        ).scalar_one()

    assert remaining == 1


def test_a_history_row_survives_with_its_zone_detached(engine) -> None:
    """귀속이 풀린 행(`zone_id IS NULL`)이 유효하다 — 존 삭제 슬롯이 낼 모양이 이것이다."""
    with engine.begin() as conn:
        row_id = _insert(conn, zone_id=None)

    with engine.connect() as conn:
        stored = conn.execute(
            text("select zone_id, store_id from zone_schedule_changes where id = :id"),
            {"id": str(row_id)},
        ).one()

    assert stored.zone_id is None
    assert stored.store_id == STORE_ID


def test_deleting_the_store_takes_its_history_with_it(engine) -> None:
    """매장 FK 는 CASCADE 다 — 존 FK 와 갈리는 자리다.

    매장이 이 표의 소유자라, 매장이 사라진 이력은 어느 매장 것인지 말할 수 없는 행이 된다.
    """
    with engine.begin() as conn:
        _insert(conn, zone_id=None)

    with engine.begin() as conn:
        # 존이 남아 있으면 그 FK 가 매장 삭제를 막는다 — 여기서 재는 것은 이력 쪽이다.
        conn.execute(text("delete from zones where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})

    with engine.connect() as conn:
        remaining = conn.execute(
            text("select count(*) from zone_schedule_changes where store_id = :id"),
            {"id": str(STORE_ID)},
        ).scalar_one()

    assert remaining == 0


def test_an_unknown_actor_is_rejected_because_that_column_has_a_foreign_key(engine) -> None:
    """`actor_member_id` 에 FK 가 **있다** — 형제 표(`zone_operation_modes`)와 갈리는 자리다.

    추적 창구가 이 칸으로 `members` 를 조인해 이름을 함께 낸다. 조인하는 칸에 FK 가 없으면
    없는 회원을 가리키는 값이 저장돼 그 조인이 조용히 빈 이름을 내고, 화면은 *"누군가"* 가
    고쳤다고 쓴다.
    """
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            _insert(conn, actor_member_id=uuid4())


def test_a_row_without_an_actor_is_accepted(engine) -> None:
    """이관·시스템이 만든 행에는 누른 사람이 없다 — 그래서 nullable 이다."""
    with engine.begin() as conn:
        row_id = _insert(conn, cause="MIGRATION", actor_member_id=None)

    with engine.connect() as conn:
        stored = conn.execute(
            text("select actor_member_id from zone_schedule_changes where id = :id"),
            {"id": str(row_id)},
        ).scalar_one()

    assert stored is None


def test_the_lookup_index_stands_on_zone_and_newest_first(engine) -> None:
    """`(zone_id, created_at DESC)` 인덱스가 그 **방향까지** 서 있다.

    되돌리기 질의가 그 존의 *"마지막 묶음"* 이라 방향이 뒤집히면 첫 묶음을 고른다.
    """
    with engine.connect() as conn:
        indexdef = conn.execute(
            text(
                """
                select indexdef from pg_indexes
                where schemaname = 'public'
                  and tablename = 'zone_schedule_changes'
                  and indexname = 'ix_zone_schedule_changes_zone_created'
                """
            )
        ).scalar_one()

    assert "(zone_id, created_at DESC)" in indexdef


def test_the_group_index_stands(engine) -> None:
    """묶음째 읽기가 이 축이다 — 되돌리기가 `group_id` 하나로 형제 행을 긁는다."""
    with engine.connect() as conn:
        indexdef = conn.execute(
            text(
                """
                select indexdef from pg_indexes
                where schemaname = 'public'
                  and tablename = 'zone_schedule_changes'
                  and indexname = 'ix_zone_schedule_changes_group'
                """
            )
        ).scalar_one()

    assert "(group_id)" in indexdef


def test_rows_of_one_transaction_share_one_created_at(engine) -> None:
    """`server_default now()` 가 트랜잭션 시계라 한 묶음의 행이 같은 시각을 갖는다.

    *"마지막 묶음"* 판정과 추적 목록의 정렬이 이 성질 위에 선다 — 앱이 행마다 시각을 지어
    넣기 시작하면 그 성질이 호출부의 성실함에 매달린다.
    """
    group_id = uuid4()
    with engine.begin() as conn:
        _insert(conn, before=(1, AT), after=(1, AT), group_id=group_id)
        _insert(conn, before=(2, AT), after=(2, AT), group_id=group_id)

    with engine.connect() as conn:
        stamps = {
            row.created_at
            for row in conn.execute(
                text("select created_at from zone_schedule_changes where group_id = :id"),
                {"id": str(group_id)},
            )
        }

    assert len(stamps) == 1
