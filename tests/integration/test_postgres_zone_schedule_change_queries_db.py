"""시간표 변경 이력 조회(`ZoneScheduleChangeQueries`) 실 DB 통합 테스트.

단위 계약 테스트(`tests/unit/test_zone_schedule_change_queries_contract.py`)는 세션 대역이라
SQL 문자열과 조립 규칙만 본다 — 왼쪽 조인이 진짜로 이름을 붙이는지, keyset 커서가 페이지
둘을 겹침·누락 없이 잇는지는 그 그물 밖이다(한 번의 호출로는 안 보이고 두 페이지를 이어
붙여야 보인다). 이 파일이 그 자리를 맡는다. 로컬 Postgres 가 떠 있을 때만 실행 — 없으면
skip. 가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

이 조회에서만 재야 하는 것이 셋이다.

- **커서가 동점 시각을 가른다.** 한 묶음의 행이 전부 같은 `created_at` 을 갖는 것이 이
  표에서는 예외가 아니라 정상이라, 동점 키가 없으면 페이지 경계에서 행이 겹치거나 빠진다.
  그 증상은 **한 페이지만 봐서는 안 보인다.**
- **조인 둘이 왼쪽이다.** 존이 지워진 이력과 시스템이 만든 이력이 목록에 남는지는 그 두
  부류를 실제로 심어 봐야 갈린다.
- **경계가 이 표의 컬럼이다.** `zones` 를 지나 걸면 존이 지워진 이력이 경계 밖으로 밀린다 —
  대역에서는 `zones.store_id` 가 문장에 없다는 것까지만 보인다.
- **좌표 네 칸이 그대로 실린다.** 전·후 두 벌이라(2026-08-24) 한 벌만 옮기면 이동한 줄이
  화면에서 값 변경과 구분되지 않고, 한쪽이 통째로 빈 생성·삭제 줄은 그 **빈 칸**이 곧
  뜻이라 조인·투영을 지나며 살아 있어야 한다.
"""

from __future__ import annotations

from datetime import time
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.queries.postgres_zone_schedule_change_queries import (
    PostgresZoneScheduleChangeQueries,
)
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind

from tests.integration.conftest import DB_URL, make_integration_engine


# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
STORE_ID = UUID("019701ce-0000-7000-8000-0000000f3a01")
OTHER_STORE_ID = UUID("019701ce-0000-7000-8000-0000000f3a02")
ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f3b01")
FOREIGN_ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f3b02")
MEMBER_ID = UUID("019701ce-0000-7000-8000-0000000f3c01")

# 좌표는 `(요일, 시각)` 한 벌이다. 시각을 한 값으로 고정해 두면 행을 가르는 축이 요일
# 하나로 남아, 아래 테스트들이 "몇째 줄인가" 를 요일로만 말할 수 있다.
AT = time(7, 0)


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
        # 이력을 먼저 지운다 — 존 FK 가 NO ACTION 이라 남아 있으면 존 DELETE 가 막힌다.
        conn.execute(
            text("delete from zone_schedule_changes where store_id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )
        conn.execute(
            text("delete from zones where store_id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )
        conn.execute(
            text("delete from stores where id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )
        conn.execute(text("delete from members where id = :id"), {"id": str(MEMBER_ID)})


def _seed(engine) -> None:
    with engine.begin() as conn:
        for store_id, name in ((STORE_ID, "추적 매장"), (OTHER_STORE_ID, "추적 남의 매장")):
            conn.execute(
                text(
                    """
                    insert into stores (id, name, address, region, store_type, status)
                    values (:id, :name, '주소', '지역', 'CAFE', 'ACTIVE')
                    """
                ),
                {"id": str(store_id), "name": name},
            )
        for zone_id, store_id, name in (
            (ZONE_ID, STORE_ID, "홀"),
            (FOREIGN_ZONE_ID, OTHER_STORE_ID, "남의 홀"),
        ):
            conn.execute(
                text("insert into zones (id, store_id, name) values (:id, :store_id, :name)"),
                {"id": str(zone_id), "store_id": str(store_id), "name": name},
            )
        conn.execute(
            text(
                """
                insert into members (id, name, oauth_provider, oauth_subject, status)
                values (:id, '김사장', 'google', :subject, 'active')
                """
            ),
            {"id": str(MEMBER_ID), "subject": f"zone-schedule-change-queries:{MEMBER_ID}"},
        )


def _queries(engine) -> PostgresZoneScheduleChangeQueries:
    return PostgresZoneScheduleChangeQueries(sessionmaker(engine))


def _insert(
    conn,
    *,
    store_id: UUID = STORE_ID,
    zone_id: UUID | None = ZONE_ID,
    before: tuple[int, time] | None = (1, AT),
    after: tuple[int, time] | None = (1, AT),
    kind: str = "UPDATED",
    cause: str = "FEEDBACK",
    actor_member_id: UUID | None = MEMBER_ID,
    group_id: UUID | None = None,
) -> UUID:
    """이력 한 줄을 손으로 심는다 — 저장소를 안 거친다.

    조회 갈래의 테스트가 정본 저장소에 매달리면 그쪽이 깨졌을 때 여기도 함께 빨개져
    원인이 흐려진다(형제 조회 테스트와 같은 규율).

    NOTE 좌표를 **한 벌씩 통째로** 받는다(`(요일, 시각)` 또는 `None`). 네 칸을 따로 받으면
    저장 CHECK(`ck_zone_schedule_changes_coordinate_pair`)가 막는 반쪽짜리 좌표를 이 헬퍼가
    지어낼 수 있고, 그때 빨개지는 것은 조회가 아니라 심는 쪽이다.
    """
    row_id = uuid4()
    before_iso_weekday, before_at = before if before is not None else (None, None)
    after_iso_weekday, after_at = after if after is not None else (None, None)
    conn.execute(
        text(
            """
            insert into zone_schedule_changes
                (id, group_id, store_id, zone_id,
                 before_iso_weekday, before_at, after_iso_weekday, after_at, kind,
                 before_c, after_c, cause, actor_member_id)
            values (:id, :group_id, :store_id, :zone_id,
                    :before_iso_weekday, :before_at, :after_iso_weekday, :after_at, :kind,
                    23, 24, :cause, :actor_member_id)
            """
        ),
        {
            "id": str(row_id),
            "group_id": str(group_id or uuid4()),
            "store_id": str(store_id),
            "zone_id": None if zone_id is None else str(zone_id),
            "before_iso_weekday": before_iso_weekday,
            "before_at": before_at,
            "after_iso_weekday": after_iso_weekday,
            "after_at": after_at,
            "kind": kind,
            "cause": cause,
            "actor_member_id": None if actor_member_id is None else str(actor_member_id),
        },
    )
    return row_id


def test_a_row_carries_both_joined_names(engine) -> None:
    """존 이름과 회원 이름이 한 줄에 실린다 — 추적 목록 한 줄이 이 모양이다."""
    with engine.begin() as conn:
        row_id = _insert(conn)

    [view] = _queries(engine).list_changes(store_id=STORE_ID, limit=20, after=None)

    assert view.id == row_id
    assert view.zone_id == ZONE_ID
    assert view.zone_name == "홀"
    assert view.actor_member_id == MEMBER_ID
    assert view.actor_name == "김사장"
    assert view.kind is ScheduleChangeKind.UPDATED
    assert view.cause is ScheduleChangeCause.FEEDBACK
    assert (view.before_c, view.after_c) == (23, 24)


def test_the_projection_carries_all_four_coordinate_columns(engine) -> None:
    """좌표 **네 칸**이 투영에 그대로 실린다 — 화면이 *"어디서 어디로"* 를 그리는 근거다.

    한 벌만 옮기면 이동(`MOVED`)한 줄이 값 변경과 구분되지 않아, 목록이 *"07:00 을
    06:50 으로 옮겼다"* 를 말할 수단을 잃는다.
    """
    with engine.begin() as conn:
        row_id = _insert(conn, before=(1, AT), after=(3, time(6, 50)), kind="MOVED")

    [view] = _queries(engine).list_changes(store_id=STORE_ID, limit=20, after=None)

    assert view.id == row_id
    assert (view.before_iso_weekday, view.before_at) == (1, AT)
    assert (view.after_iso_weekday, view.after_at) == (3, time(6, 50))
    assert view.kind is ScheduleChangeKind.MOVED


@pytest.mark.parametrize(
    "before,after,kind",
    [
        (None, (1, AT), "CREATED"),
        ((1, AT), None, "DELETED"),
    ],
)
def test_a_one_sided_coordinate_keeps_its_empty_half(engine, before, after, kind: str) -> None:
    """한쪽이 통째로 빈 줄이 그 모양 그대로 나온다 — **빈 칸이 뜻을 진다.**

    생성은 `before` 가, 삭제는 `after` 가 없다. 투영이 빈 칸을 다른 벌의 값으로 메우면
    화면은 있지도 않았던 전환점을 그리고, 되돌리기는 되세울 좌표를 잘못 고른다.
    """
    with engine.begin() as conn:
        _insert(conn, before=before, after=after, kind=kind)

    [view] = _queries(engine).list_changes(store_id=STORE_ID, limit=20, after=None)

    assert (view.before_iso_weekday, view.before_at) == (before or (None, None))
    assert (view.after_iso_weekday, view.after_at) == (after or (None, None))
    assert view.kind is ScheduleChangeKind(kind)


def test_history_of_a_deleted_zone_stays_in_the_list(engine) -> None:
    """귀속이 풀린 이력이 목록에 남는다 — 안쪽 조인이면 통째로 사라진다.

    존을 지웠다고 그 존을 고친 기록이 함께 사라지면 이 표를 세운 이유가 무너진다.
    """
    with engine.begin() as conn:
        orphan_id = _insert(conn, zone_id=None, cause="OPERATOR")

    views = _queries(engine).list_changes(store_id=STORE_ID, limit=20, after=None)

    assert [view.id for view in views] == [orphan_id]
    assert views[0].zone_id is None
    assert views[0].zone_name is None


def test_history_without_an_actor_stays_in_the_list(engine) -> None:
    """이관·시스템이 만든 행도 목록에 남는다 — 회원 조인도 왼쪽이다."""
    with engine.begin() as conn:
        row_id = _insert(conn, actor_member_id=None, cause="MIGRATION")

    [view] = _queries(engine).list_changes(store_id=STORE_ID, limit=20, after=None)

    assert view.id == row_id
    assert view.actor_member_id is None
    assert view.actor_name is None


def test_another_store_is_not_in_the_list(engine) -> None:
    """경계가 실제로 막는다 — 남의 매장 이력은 한 줄도 안 나온다."""
    with engine.begin() as conn:
        mine = _insert(conn)
        _insert(conn, store_id=OTHER_STORE_ID, zone_id=FOREIGN_ZONE_ID)

    views = _queries(engine).list_changes(store_id=STORE_ID, limit=20, after=None)

    assert [view.id for view in views] == [mine]


def test_a_store_without_history_is_an_empty_list(engine) -> None:
    """매장이 없어도 빈 목록이다 — 존재 판정은 이 슬롯의 일이 아니다."""
    queries = _queries(engine)
    assert queries.list_changes(store_id=STORE_ID, limit=20, after=None) == []
    assert queries.list_changes(store_id=uuid4(), limit=20, after=None) == []


def test_the_cursor_walks_a_batch_of_identical_timestamps_without_gaps(engine) -> None:
    """**한 묶음이 같은 시각이라** 동점 키가 없으면 여기서 행이 겹치거나 빠진다.

    다섯 행을 한 트랜잭션에 심어 `created_at` 을 같게 만든 뒤 두 행씩 걸어 나간다. 페이지를
    이어 붙인 결과가 한 번에 읽은 결과와 **같아야** 하고, 그 등식이 곧 커서 계약이다.
    """
    group_id = uuid4()
    with engine.begin() as conn:
        for iso_weekday in range(1, 6):
            _insert(conn, before=(iso_weekday, AT), after=(iso_weekday, AT), group_id=group_id)

    queries = _queries(engine)
    whole = queries.list_changes(store_id=STORE_ID, limit=20, after=None)
    assert len({view.created_at for view in whole}) == 1, "한 트랜잭션인데 시각이 갈렸다"

    walked = []
    cursor = None
    for _ in range(5):
        page = queries.list_changes(store_id=STORE_ID, limit=2, after=cursor)
        if not page:
            break
        walked.extend(page)
        cursor = (page[-1].created_at, page[-1].id)

    assert [view.id for view in walked] == [view.id for view in whole]
    assert len({view.id for view in walked}) == 5, "같은 행이 두 페이지에 걸쳐 나왔다"


def test_the_newest_change_comes_first(engine) -> None:
    """최신순이다 — 추적 창구가 *"방금 무엇이 바뀌었나"* 를 먼저 보여준다."""
    with engine.begin() as conn:
        older = _insert(conn, before=(1, AT), after=(1, AT))
    with engine.begin() as conn:
        newer = _insert(conn, before=(2, AT), after=(2, AT))

    views = _queries(engine).list_changes(store_id=STORE_ID, limit=20, after=None)

    assert [view.id for view in views] == [newer, older]


def test_the_limit_caps_the_page(engine) -> None:
    with engine.begin() as conn:
        for iso_weekday in range(1, 5):
            _insert(conn, before=(iso_weekday, AT), after=(iso_weekday, AT))

    views = _queries(engine).list_changes(store_id=STORE_ID, limit=2, after=None)

    assert len(views) == 2


def test_operator_and_feedback_share_one_list(engine) -> None:
    """어휘로 안 거른다 — 둘이 한 목록에 떠야 *"누가 고쳤나"* 가 갈린다(스펙 §3.2)."""
    with engine.begin() as conn:
        _insert(conn, before=(1, AT), after=(1, AT), cause="OPERATOR")
        _insert(conn, before=(2, AT), after=(2, AT), cause="FEEDBACK")

    views = _queries(engine).list_changes(store_id=STORE_ID, limit=20, after=None)

    assert {view.cause for view in views} == {
        ScheduleChangeCause.OPERATOR,
        ScheduleChangeCause.FEEDBACK,
    }
