"""시간표 변경 이력(`zone_schedule_changes`) 저장소 실 DB 통합 테스트.

단위 계약 테스트(`tests/unit/test_zone_schedule_change_repository_contract.py`)는 세션
대역이라 SQL 문자열과 시그니처만 본다 — 묶음이 진짜로 한 시각에 저장되는지, 경계 술어가 남의
매장 묶음을 실제로 막는지, *"마지막 묶음"* 이 형제 묶음 사이에서 올바로 골라지는지는 그
그물 밖이다. 이 파일이 그 자리를 맡는다. 로컬 Postgres 가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

이 저장소에서만 재야 하는 것이 다섯이다.

- **한 묶음이 한 시각이다.** `created_at` 을 DB 가 정하므로 대역으로는 그 값이 안 보인다 —
  같은 트랜잭션의 행들이 같은 시각을 갖는다는 성질 위에 아래 *"마지막 묶음"* 이 선다.
- **`find_latest_group` 이 묶음째다.** 마지막 **행** 하나를 고르는 구현으로 바뀌어도 단건
  묶음에서는 답이 같아 조용히 지나간다 — 형제가 여럿인 묶음이라야 갈린다.
- **경계가 진짜로 막는다.** 남의 매장 묶음을 `group_id` 만으로 부르면 빈 목록이어야 한다.
  대역에서는 술어가 문장에 있다는 것까지만 보인다.
- **귀속이 풀린 이력도 되읽힌다.** `zone_id IS NULL` 인 행을 엔티티로 복원하지 못하면
  존을 지운 매장의 추적·되돌리기가 통째로 터진다.
- **쿨다운의 재료가 어휘 둘만 센다.** 대역에서는 술어가 문장에 있다는 것까지만 보이고,
  운영자 묶음이 그 앞의 피드백을 가리는지는 행이 여럿인 실 표라야 갈린다.
"""

from __future__ import annotations

from datetime import datetime, time, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.repositories.postgres_zone_schedule_change_repository import (
    PostgresZoneScheduleChangeRepository,
)
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange

from tests.integration.conftest import DB_URL, make_integration_engine


# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
STORE_ID = UUID("019701ce-0000-7000-8000-0000000f2a01")
OTHER_STORE_ID = UUID("019701ce-0000-7000-8000-0000000f2a02")
ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f2b01")
OTHER_ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f2b02")
# 남의 매장 존. 경계가 실제로 막는지를 재는 유일한 재료다.
FOREIGN_ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f2b03")
MEMBER_ID = UUID("019701ce-0000-7000-8000-0000000f2c01")

NOW = datetime(2026, 8, 21, 3, 0, tzinfo=timezone.utc)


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
        # 자식 → 부모 순서다(FK 방향이 그렇다). **이력을 먼저 지우는 것이 선택이 아니다** —
        # 존 FK 가 NO ACTION 이라 남아 있으면 아래 존 DELETE 가 막힌다.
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
        for store_id, name in ((STORE_ID, "이력 매장"), (OTHER_STORE_ID, "이력 남의 매장")):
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
            (OTHER_ZONE_ID, STORE_ID, "주방"),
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
                values (:id, '이력 회원', 'google', :subject, 'active')
                """
            ),
            {"id": str(MEMBER_ID), "subject": f"zone-schedule-change-repo:{MEMBER_ID}"},
        )


def _repo(engine) -> PostgresZoneScheduleChangeRepository:
    return PostgresZoneScheduleChangeRepository(sessionmaker(engine))


def _change(
    *,
    group_id: UUID,
    store_id: UUID = STORE_ID,
    zone_id: UUID | None = ZONE_ID,
    iso_weekday: int = 1,
    at: time = time(7, 0),
    to: tuple[int, time] | None = None,
    kind: ScheduleChangeKind = ScheduleChangeKind.UPDATED,
    before_c: int | None = 23,
    after_c: int | None = 24,
    cause: ScheduleChangeCause = ScheduleChangeCause.FEEDBACK,
    actor_member_id: UUID | None = MEMBER_ID,
) -> ZoneScheduleChange:
    # 좌표 두 벌은 `kind` 가 정한다 — 어긋나면 엔티티가 거절하므로 여기서 짝을 맞춘다.
    # 호출부는 여전히 좌표 한 벌만 말하고, `MOVED` 만 옮길 자리(`to`)를 더 준다.
    here = (iso_weekday, at)
    there = to if to is not None else here
    before = None if kind is ScheduleChangeKind.CREATED else here
    after = None if kind is ScheduleChangeKind.DELETED else there
    return ZoneScheduleChange(
        id=uuid4(),
        group_id=group_id,
        store_id=store_id,
        zone_id=zone_id,
        before_iso_weekday=before[0] if before else None,
        before_at=before[1] if before else None,
        after_iso_weekday=after[0] if after else None,
        after_at=after[1] if after else None,
        kind=kind,
        before_c=before_c,
        after_c=after_c,
        cause=cause,
        actor_member_id=actor_member_id,
        # 앱 시계다 — 저장은 이 값을 버리고 DB 시계를 찍는다(아래 테스트가 그것을 잰다).
        created_at=NOW,
    )


def test_a_group_lands_as_one_batch_and_comes_back_rebuilt(engine) -> None:
    """묶음 셋이 한 번에 저장되고, 반환은 저장된 값으로 다시 세운 엔티티다."""
    repo = _repo(engine)
    group_id = uuid4()

    stored = repo.record(
        changes=[
            _change(group_id=group_id, iso_weekday=1),
            _change(group_id=group_id, iso_weekday=2),
            _change(group_id=group_id, iso_weekday=3),
        ]
    )

    assert [change.after_iso_weekday for change in stored] == [1, 2, 3]
    assert all(isinstance(change, ZoneScheduleChange) for change in stored)
    assert {change.group_id for change in stored} == {group_id}
    with engine.connect() as conn:
        count = conn.execute(
            text("select count(*) from zone_schedule_changes where group_id = :id"),
            {"id": str(group_id)},
        ).scalar_one()
    assert count == 3


def test_the_stored_time_is_the_database_clock_not_the_entity(engine) -> None:
    """엔티티가 든 `created_at` 은 버려지고 DB 시계가 찍힌다 — 묶음이 한 시각을 갖는 근거.

    앱이 행마다 시각을 지어 넣으면 *"마지막 묶음"* 판정과 추적 목록의 정렬이 호출부의
    성실함에 매달린다.
    """
    repo = _repo(engine)
    group_id = uuid4()

    stored = repo.record(
        changes=[
            _change(group_id=group_id, iso_weekday=1),
            _change(group_id=group_id, iso_weekday=2),
        ]
    )

    assert {change.created_at for change in stored} != {NOW}, "앱 시계가 그대로 저장됐다"
    assert len({change.created_at for change in stored}) == 1, "한 묶음이 두 시각을 갖는다"


def test_recording_nothing_writes_nothing(engine) -> None:
    """바뀐 것이 없는 저장이 정상 경로다 — 창구가 분기하지 않아도 되게 여기서 접는다."""
    repo = _repo(engine)

    assert repo.record(changes=[]) == []

    with engine.connect() as conn:
        count = conn.execute(
            text("select count(*) from zone_schedule_changes where store_id = :id"),
            {"id": str(STORE_ID)},
        ).scalar_one()
    assert count == 0


def test_a_row_that_breaks_a_check_takes_the_whole_batch_down(engine) -> None:
    """어휘 밖 값 하나가 묶음 전체를 되감는다 — 문장이 하나라서 반쯤 저장되는 상태가 없다.

    엔티티를 지나면 여기 올 수 없는 값이라(도메인이 먼저 막는다) 저장 CHECK 를 직접
    겨눈다 — 창구를 안 지나는 경로의 마지막 그물이 실제로 서 있는지가 이 테스트의 대상이다.
    """
    repo = _repo(engine)
    group_id = uuid4()
    poisoned = _change(group_id=group_id, iso_weekday=2)
    # `model_construct` 로 검증을 건너뛴다 — 도메인이 아니라 **저장**이 막는지를 잰다.
    # 겨누는 CHECK 는 `ck_zone_schedule_changes_weekday` 이고, 좌표가 두 벌이라 **양쪽 다**
    # 범위 밖으로 민다: 한쪽만 밀면 그 CHECK 가 반쪽만 걸려 무엇이 막았는지가 흐려진다.
    poisoned = poisoned.model_construct(
        **{**poisoned.__dict__, "before_iso_weekday": 9, "after_iso_weekday": 9}
    )

    with pytest.raises(IntegrityError):
        repo.record(changes=[_change(group_id=group_id, iso_weekday=1), poisoned])

    with engine.connect() as conn:
        count = conn.execute(
            text("select count(*) from zone_schedule_changes where group_id = :id"),
            {"id": str(group_id)},
        ).scalar_one()
    assert count == 0, "묶음이 반쯤 저장됐다 — 되돌리기가 형제 행 일부만 무르게 된다"


def test_the_group_lookup_is_bounded_by_the_store(engine) -> None:
    """남의 매장 묶음은 `group_id` 를 알아도 빈 목록이다 — 되돌리기의 IDOR 자리."""
    repo = _repo(engine)
    group_id = uuid4()
    repo.record(changes=[_change(group_id=group_id, store_id=OTHER_STORE_ID, zone_id=FOREIGN_ZONE_ID)])

    assert repo.find_by_group(store_id=STORE_ID, group_id=group_id) == []
    assert len(repo.find_by_group(store_id=OTHER_STORE_ID, group_id=group_id)) == 1


def test_the_group_comes_back_in_coordinate_order(engine) -> None:
    """한 묶음은 같은 시각에 저장돼 시각으로 차례가 안 정해진다 — 좌표가 그 차례다."""
    repo = _repo(engine)
    group_id = uuid4()
    repo.record(
        changes=[
            _change(group_id=group_id, iso_weekday=3, at=time(20, 0)),
            _change(group_id=group_id, iso_weekday=1, at=time(16, 0)),
            _change(group_id=group_id, iso_weekday=1, at=time(7, 0)),
        ]
    )

    found = repo.find_by_group(store_id=STORE_ID, group_id=group_id)

    assert [change.after_coordinate for change in found] == [
        (1, time(7, 0)),
        (1, time(16, 0)),
        (3, time(20, 0)),
    ]


def test_an_unknown_group_is_an_empty_list(engine) -> None:
    repo = _repo(engine)
    assert repo.find_by_group(store_id=STORE_ID, group_id=uuid4()) == []


def test_the_latest_group_is_the_whole_batch_not_the_last_row(engine) -> None:
    """확장으로 함께 밀린 형제까지 나온다 — 행 하나만 고르면 나머지가 밀린 채 남는다."""
    repo = _repo(engine)
    older = uuid4()
    newer = uuid4()
    repo.record(changes=[_change(group_id=older, iso_weekday=1)])
    repo.record(
        changes=[
            _change(group_id=newer, iso_weekday=2, cause=ScheduleChangeCause.FEEDBACK),
            _change(group_id=newer, iso_weekday=3, cause=ScheduleChangeCause.FEEDBACK_EXPAND),
        ]
    )

    found = repo.find_latest_group(zone_id=ZONE_ID)

    assert {change.group_id for change in found} == {newer}
    assert [change.after_iso_weekday for change in found] == [2, 3]


def test_the_latest_group_is_per_zone(engine) -> None:
    """형제 존의 더 최근 이력이 이 존의 답을 바꾸지 않는다."""
    repo = _repo(engine)
    mine = uuid4()
    theirs = uuid4()
    repo.record(changes=[_change(group_id=mine, zone_id=ZONE_ID)])
    repo.record(changes=[_change(group_id=theirs, zone_id=OTHER_ZONE_ID)])

    found = repo.find_latest_group(zone_id=ZONE_ID)

    assert {change.group_id for change in found} == {mine}


def test_an_operator_group_is_still_a_candidate(engine) -> None:
    """**어휘로 거르지 않는다** — 운영자가 저장한 묶음도 마지막 묶음이 될 수 있다.

    피드백 묶음만 후보로 치는 구현이면 사장님이 방금 저장한 편집이 마지막에서 밀리고,
    확장이 그보다 앞선 묶음을 아직 번질 수 있는 것으로 읽는다. 무엇을 확장할 수 있나 하는
    판정은 형제 행을 봐야 하므로 창구가 진다(포트 docstring).
    """
    repo = _repo(engine)
    first = uuid4()
    operator = uuid4()
    repo.record(changes=[_change(group_id=first)])
    repo.record(changes=[_change(group_id=operator, cause=ScheduleChangeCause.OPERATOR)])

    found = repo.find_latest_group(zone_id=ZONE_ID)

    assert {change.group_id for change in found} == {operator}
    assert {change.cause for change in found} == {ScheduleChangeCause.OPERATOR}


# ---------------------------------------------------------------------------
# 쿨다운의 재료 — `find_last_feedback_adjusted_at`
# ---------------------------------------------------------------------------


def test_the_cooldown_time_counts_only_the_feedback_causes(engine) -> None:
    """어휘 다섯 중 둘만 센다 — 운영자·점주 편집과 이관은 쿨다운을 안 건다.

    사장님이 누른 적이 없는 변경에는 *"효과를 보기 전에 또 누른다"* 가 성립하지 않는다.
    이 그물이 없으면 운영자가 대시보드로 전환점 하나만 고쳐도 그 직후의 피드백이 429 다.
    """
    repo = _repo(engine)
    repo.record(changes=[_change(group_id=uuid4(), cause=ScheduleChangeCause.OPERATOR)])
    repo.record(changes=[_change(group_id=uuid4(), cause=ScheduleChangeCause.OWNER)])
    repo.record(changes=[_change(group_id=uuid4(), cause=ScheduleChangeCause.MIGRATION)])

    assert repo.find_last_feedback_adjusted_at(zone_id=ZONE_ID) is None


def test_an_expansion_counts_as_a_feedback_adjustment(engine) -> None:
    """확장으로 함께 밀린 행도 센다 — 같은 승인이 민 값이다."""
    repo = _repo(engine)
    repo.record(changes=[_change(group_id=uuid4(), cause=ScheduleChangeCause.FEEDBACK_EXPAND)])

    assert repo.find_last_feedback_adjusted_at(zone_id=ZONE_ID) is not None


def test_an_operator_group_does_not_hide_the_feedback_before_it(engine) -> None:
    """**이 판의 샘을 재는 표다.** 마지막 묶음이 운영자 것이어도 그 앞의 피드백이 남는다.

    `find_latest_group` 이 낸 묶음에서 어휘로 거르면 여기서 빈손이 되어 쿨다운이 풀린다 —
    피드백으로부터 얼마 안 지났는데 통과한다. 그래서 시각을 직접 묻는 슬롯을 따로 열었다.
    """
    repo = _repo(engine)
    pressed = repo.record(changes=[_change(group_id=uuid4(), cause=ScheduleChangeCause.FEEDBACK)])
    repo.record(changes=[_change(group_id=uuid4(), cause=ScheduleChangeCause.OPERATOR)])

    assert repo.find_last_feedback_adjusted_at(zone_id=ZONE_ID) == pressed[0].created_at


def test_the_cooldown_time_is_the_newest_feedback(engine) -> None:
    """피드백이 여럿이면 **가장 최근** 것이다."""
    repo = _repo(engine)
    repo.record(changes=[_change(group_id=uuid4())])
    newest = repo.record(changes=[_change(group_id=uuid4(), iso_weekday=2)])

    assert repo.find_last_feedback_adjusted_at(zone_id=ZONE_ID) == newest[0].created_at


def test_the_cooldown_time_is_per_zone(engine) -> None:
    """형제 존의 피드백이 이 존의 쿨다운을 걸지 않는다."""
    repo = _repo(engine)
    repo.record(changes=[_change(group_id=uuid4(), zone_id=OTHER_ZONE_ID)])

    assert repo.find_last_feedback_adjusted_at(zone_id=ZONE_ID) is None


def test_a_zone_without_history_has_no_cooldown_time(engine) -> None:
    """이력이 없으면 `None` 이고, **없는 존도 같은 답**이다 — 첫 피드백을 막지 않는다."""
    repo = _repo(engine)
    assert repo.find_last_feedback_adjusted_at(zone_id=ZONE_ID) is None
    assert repo.find_last_feedback_adjusted_at(zone_id=uuid4()) is None


def test_a_zone_without_history_is_an_empty_list(engine) -> None:
    """존이 있어도 이력이 없으면 빈 목록이고, **없는 존도 같은 답**이다."""
    repo = _repo(engine)
    assert repo.find_latest_group(zone_id=ZONE_ID) == []
    assert repo.find_latest_group(zone_id=uuid4()) == []


def test_history_whose_zone_was_detached_is_still_readable(engine) -> None:
    """`zone_id IS NULL` 인 행도 엔티티로 복원된다 — 존 삭제 슬롯이 낼 모양이 이것이다."""
    repo = _repo(engine)
    group_id = uuid4()
    repo.record(changes=[_change(group_id=group_id, zone_id=None, cause=ScheduleChangeCause.OPERATOR)])

    [found] = repo.find_by_group(store_id=STORE_ID, group_id=group_id)

    assert found.zone_id is None
    assert found.store_id == STORE_ID
    assert found.cause is ScheduleChangeCause.OPERATOR


def test_the_vocabulary_survives_the_round_trip(engine) -> None:
    """`kind`·`cause` 가 저장에서 `Text` 이고 엔티티에서 enum 이다 — 그 번역이 왕복한다."""
    repo = _repo(engine)
    group_id = uuid4()
    repo.record(
        changes=[
            _change(
                group_id=group_id,
                kind=ScheduleChangeKind.DELETED,
                cause=ScheduleChangeCause.OPERATOR,
                before_c=23,
                after_c=None,
            )
        ]
    )

    [found] = repo.find_by_group(store_id=STORE_ID, group_id=group_id)

    assert found.kind is ScheduleChangeKind.DELETED
    assert found.cause is ScheduleChangeCause.OPERATOR
    assert (found.before_c, found.after_c) == (23, None)


def test_an_owner_edit_is_stored_and_read_back_as_owner(engine) -> None:
    """점주가 앱에서 고친 묶음이 `OWNER` 로 저장되고 그대로 되읽힌다.

    `OPERATOR` 로 뭉개져 돌아오면 사장님 추적 목록에서 *"내가 고친 것"* 이 *"우리가 고친
    것"* 으로 뜬다 — 저장 CHECK 가 이 값을 모르면 여기서 저장 자체가 터진다.
    """
    repo = _repo(engine)
    group_id = uuid4()
    repo.record(changes=[_change(group_id=group_id, cause=ScheduleChangeCause.OWNER)])

    [found] = repo.find_by_group(store_id=STORE_ID, group_id=group_id)

    assert found.cause is ScheduleChangeCause.OWNER
    assert found.actor_member_id == MEMBER_ID


def test_a_moved_switch_keeps_both_coordinates(engine) -> None:
    """좌표를 옮긴 이력이 **어디서 어디로** 를 왕복한다 — 한 벌이면 못 적는 사실이다."""
    repo = _repo(engine)
    group_id = uuid4()
    repo.record(
        changes=[
            _change(
                group_id=group_id,
                iso_weekday=1,
                at=time(7, 0),
                to=(1, time(6, 50)),
                kind=ScheduleChangeKind.MOVED,
                cause=ScheduleChangeCause.OPERATOR,
            )
        ]
    )

    [found] = repo.find_by_group(store_id=STORE_ID, group_id=group_id)

    assert found.kind is ScheduleChangeKind.MOVED
    assert found.before_coordinate == (1, time(7, 0))
    assert found.after_coordinate == (1, time(6, 50))


def test_a_created_switch_has_no_before_coordinate(engine) -> None:
    """생성 이력은 **전 좌표가 통째로 빈다** — 되돌리기가 "지운다" 를 고르는 근거다."""
    repo = _repo(engine)
    group_id = uuid4()
    repo.record(
        changes=[
            _change(
                group_id=group_id,
                kind=ScheduleChangeKind.CREATED,
                before_c=None,
                after_c=23,
                cause=ScheduleChangeCause.OPERATOR,
            )
        ]
    )

    [found] = repo.find_by_group(store_id=STORE_ID, group_id=group_id)

    assert found.before_coordinate is None
    assert found.after_coordinate == (1, time(7, 0))
