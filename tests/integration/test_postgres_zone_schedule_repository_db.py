"""존 시간표(`zone_schedules`) 저장소 실 DB 통합 테스트.

단위 계약 테스트(`tests/unit/test_zone_schedule_repository_contract.py`)는 세션 대역이라
SQL 문자열과 시그니처만 본다 — 좌표를 옮기는 UPDATE 가 실제로 행을 옮기는지, 경계 조인이
진짜로 남의 매장을 막는지, 좌표 충돌 선판정이 PK 앞에서 서는지는 그 그물 밖이다. 이 파일이
그 자리를 맡는다. 로컬 Postgres 가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

이 저장소에서만 재야 하는 것이 다섯이다.

- **좌표 이동이 진짜 이동이다.** `update` 의 콜백이 `at` 을 바꾸면 행이 옮겨지고 PK 도
  따라간다 — 지우고 다시 세우는 것으로 대신하지 않는다(그러면 같은 사건이 이력 두 줄이
  되어 되돌리기가 한 번에 못 읽는다). 대역으로는 UPDATE 문장에 좌표 컬럼이 SET 절에
  들었다는 것까지만 보이고, 옛 좌표의 행이 실제로 사라졌는지는 DB 만 안다.
- **경계가 조인으로만 걸린다.** `zone_schedules` 에 `store_id` 컬럼이 없어서(D3) 매장
  술어가 `zones` 를 지난다 — 조인이 빠져도 SQL 은 유효하고 결과만 틀린다.
- **좌표 충돌이 `ValueError` 로 나온다.** 선판정(`_taken`)이 존 락 안에서 서서 PK 위반
  앞을 막는다. 그 판정이 빠지면 `IntegrityError` 가 나고, 그때 트랜잭션은 그 자리에서
  못 쓰게 된다(주변 `UnitOfWork` 경계까지 함께) — 잡아 봐야 되살아나지 않는다.
- **메모 칸이 문장마다 실린다.** `memo` 를 INSERT·UPDATE 에서 빠뜨려도 `RETURNING` 은 NULL 을
  돌려주므로 반환 엔티티만 보면 *"안 적은 것"* 과 글자 하나까지 같다 — 행을 직접 읽어야
  갈린다. 지우는 대입(`None`)이 SET 절에서 빠지는 회귀도 같은 자리다.
- **존 락의 강도가 뜻대로 작동한다.** `FOR NO KEY UPDATE` 가 무엇을 막고 무엇을 안 막는지는
  Postgres 의 행 락 충돌표에 있는 사실이고 SQL 문자열로는 안 보인다. 단위 계약 테스트는
  *"그 강도가 렌더된다"* 까지만 재고, *"그 강도가 존 삭제는 막고 자식 FK INSERT 는 안
  막는다"* 는 실 DB 만 안다. 아래 `TestTheZoneLockStrength` 가 그 셋을 잰다.

NOTE **`required_tables` 를 반드시 넘긴다.** 마이그레이션이 안 붙은 DB 에서 이 파일이
**조용히 skip** 되면 새 저장소가 검증 0 인 채로 초록이 된다.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import time
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.repositories.postgres_zone_schedule_repository import (
    PostgresZoneScheduleRepository,
)
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.values.rule import ZoneScheduleRule

from tests.integration.conftest import DB_URL, make_integration_engine


# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
STORE_ID = UUID("019701ce-0000-7000-8000-0000000f1a01")
OTHER_STORE_ID = UUID("019701ce-0000-7000-8000-0000000f1a02")
ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f1b01")
OTHER_ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f1b02")
# 남의 매장 존. 경계가 조인으로 걸리는지를 재는 유일한 재료다.
FOREIGN_ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f1b03")
# 존재하지 않는 존. 부재와 타 매장이 같은 답을 내는지 재는 자리다.
ABSENT_ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f1bff")
# 자식 FK INSERT 재료. `comfort_feedback` 이 존을 가리키는 다섯 표 중 하나이고, 피드백
# 경로(`create_feedback_usecase`)가 그 INSERT 와 시간표 쓰기를 한 트랜잭션에 담는다.
MEMBER_ID = UUID("019701ce-0000-7000-8000-0000000f1c01")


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
        # 서야 하므로 존재 여부를 안 묻고 지운다. `zone_schedules` 는 CASCADE 라 존을
        # 지우면 함께 사라지지만, 그 사실에 기대지 않고 명시로 지운다 — CASCADE 가 이
        # 파일의 검사 대상이 아니라 전제이기 때문이다.
        conn.execute(
            text("delete from zone_schedules where zone_id = any(:ids)"),
            {"ids": [str(ZONE_ID), str(OTHER_ZONE_ID), str(FOREIGN_ZONE_ID)]},
        )
        # 피드백은 존이 아니라 **매장**으로 지운다 — 이 표의 `zone_id` 는 nullable 이라
        # 존 축으로만 지우면 존이 풀린 행이 남아 아래 매장 DELETE 가 FK 로 막힌다.
        conn.execute(
            text("delete from comfort_feedback where store_id = any(:ids)"),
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
        for store_id, name in ((STORE_ID, "시간표 매장"), (OTHER_STORE_ID, "시간표 남의 매장")):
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
        # 자식 FK INSERT 를 낼 손님 한 명. `oauth_provider` 는 CHECK 어휘 안에서 고른다.
        conn.execute(
            text(
                "insert into members (id, name, oauth_provider, oauth_subject)"
                " values (:id, :name, 'kakao', :subject)"
            ),
            {"id": str(MEMBER_ID), "name": "시간표 손님", "subject": str(MEMBER_ID)},
        )


def _repo(engine) -> PostgresZoneScheduleRepository:
    return PostgresZoneScheduleRepository(sessionmaker(engine))


def _schedule(
    iso_weekday: int,
    at: time,
    setpoint_c: int | None,
    *,
    zone_id: UUID = ZONE_ID,
    memo: str | None = None,
):
    return ZoneSchedule.of_value(
        zone_id=zone_id, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c, memo=memo
    )


def _with(schedule: ZoneSchedule, **changes) -> ZoneSchedule:
    """테스트 전용 새 인스턴스 헬퍼 — `mutate` 콜백이 이제 이 모양으로 값을 갈아 끼운다(S3).

    `ZoneSchedule` 이 `frozen=True` 라(그 모듈 docstring) 이 파일의 옛 `setattr(s, ...)`
    콜백들을 전부 이 헬퍼로 바꾼다. `kind` 를 명시로 안 주면 바뀐 `setpoint_c`·`rule` 에서
    다시 고른다(`ZoneSchedule.of_value` 와 같은 규칙).
    """
    merged = schedule.model_dump()
    merged.update(changes)
    if "kind" not in changes and ("setpoint_c" in changes or "rule" in changes):
        if merged.get("rule") is not None:
            merged["kind"] = ScheduleKind.RULE
        elif merged.get("setpoint_c") is not None:
            merged["kind"] = ScheduleKind.SETPOINT
        else:
            merged["kind"] = ScheduleKind.OFF
    return ZoneSchedule(**merged)


def _memos(engine, zone_id: UUID) -> list[tuple]:
    """저장된 메모를 좌표와 함께 뜬다 — 엔티티를 안 거치고 행을 직접 본다.

    저장소가 낸 엔티티만 보면 `memo` 를 INSERT·UPDATE 에서 빠뜨린 회귀가 안 잡힌다:
    빠뜨려도 `RETURNING` 이 NULL 을 돌려주므로 *"안 적은 것"* 과 글자 하나까지 같다.
    """
    with engine.connect() as conn:
        return [
            (row.iso_weekday, row.at, row.memo)
            for row in conn.execute(
                text(
                    """
                    select iso_weekday, at, memo from zone_schedules
                    where zone_id = :zone_id order by iso_weekday, at
                    """
                ),
                {"zone_id": str(zone_id)},
            )
        ]


def _rows(engine, zone_id: UUID) -> list[tuple]:
    with engine.connect() as conn:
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


def _kinds(engine, zone_id: UUID) -> list[tuple]:
    """저장된 `kind` 를 좌표와 함께 뜬다 — 엔티티를 안 거치고 행을 직접 본다.

    S3 — `kind` 는 독립 필드라(`ZoneSchedule.kind`) 저장소가 계산으로 되짚지 않고 엔티티가
    든 값을 그대로 싣는다. 그래도 반환 엔티티만 보면 `UPDATE` 의 SET 절에서 `kind` 자체가
    빠지는 회귀(옛 값이 조용히 남는 것)는 안 잡힌다 — 되읽기(`RETURNING`)가 커밋된 행을
    그대로 읽어서다. 행을 직접 읽어야 SET 절 누락이 갈린다(`_memos` 와 같은 근거).
    """
    with engine.connect() as conn:
        return [
            (row.iso_weekday, row.at, row.kind)
            for row in conn.execute(
                text(
                    """
                    select iso_weekday, at, kind from zone_schedules
                    where zone_id = :zone_id order by iso_weekday, at
                    """
                ),
                {"zone_id": str(zone_id)},
            )
        ]


def _seed_switches(repo, *switches: ZoneSchedule) -> None:
    """세울 전환점들을 차례로 저장한다 — 저장 단위가 전환점 하나라 반복이 곧 준비다."""
    for switch in switches:
        repo.create(store_id=STORE_ID, zone_id=switch.zone_id, schedule=switch)


# ---------------------------------------------------------------------------- #
# 왕복                                                                           #
# ---------------------------------------------------------------------------- #


def test_create_then_find_all_round_trips_every_field(engine):
    """넣은 좌표·값이 그대로 돌아온다 — `06:50` 도 반올림 없이 저장된다.

    30분 격자였다면 표현할 수 없던 시각이라(사장님의 *"오픈 10분 전"* 이 30분으로 밀렸던
    자리다) 여기서 명시로 잰다. 끄기(`None`)도 한 벌 넣어 값이 비는 전환점이 왕복하는지
    함께 본다.
    """
    repo = _repo(engine)
    _seed_switches(
        repo,
        _schedule(1, time(6, 50), 23),
        _schedule(1, time(14, 30), None),
        _schedule(6, time(10, 0), 23),
    )

    listed = repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)
    assert [(s.iso_weekday, s.at, s.setpoint_c) for s in listed] == [
        (1, time(6, 50), 23),
        (1, time(14, 30), None),
        (6, time(10, 0), 23),
    ]


def test_a_rule_switch_round_trips_as_rule_not_off(engine):
    """S3 — `RULE` 행이 `find_all` 에서도 `RULE` 로 돌아온다. **C3-b 핵심 회귀.**

    `RULE` 도 `setpoint_c IS NULL` 이라, 복원 매핑이 `row["kind"]` 를 안 읽고 옛 S1 방식
    (`setpoint_c` 의 널 여부에서 계산)으로 되돌아가면 이 행은 조용히 `OFF` 로 복원된다.
    그러면 같은 행을 존 목록(`kind` 를 DB 컬럼에서 직접 읽는 별도 조회 경로, S2)은
    `RULE` 이라 답하고 시간표 조회(`GetZoneScheduleUsecase` → 이 저장소)는 `OFF` 라고
    답해 화면이 서로 다른 이야기를 듣는다. `rule` 값 자체가 손실 없이 돌아오는지도
    함께 잰다 — 조건 목록이 깎이면 발사기(S4)가 존재하지 않는 규칙을 판정하게 된다.
    """
    repo = _repo(engine)
    rule = ZoneScheduleRule.model_validate(
        {
            "rules": [
                {
                    "id": "high-temp",
                    "comparison": "AT_LEAST",
                    "threshold_c": 25,
                    "action": "SETPOINT",
                    "setpoint_c": 23,
                },
                {
                    "id": "low-temp",
                    "comparison": "AT_MOST",
                    "threshold_c": 22,
                    "action": "OFF",
                    "setpoint_c": None,
                },
            ]
        }
    )
    switch = ZoneSchedule(
        zone_id=ZONE_ID,
        iso_weekday=1,
        at=time(23, 0),
        kind=ScheduleKind.RULE,
        setpoint_c=None,
        rule=rule,
    )

    repo.create(store_id=STORE_ID, zone_id=ZONE_ID, schedule=switch)
    listed = repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)

    assert len(listed) == 1
    restored = listed[0]
    assert restored.kind is ScheduleKind.RULE, (
        f"RULE 행이 {restored.kind} 로 복원됐다 — 존 목록과 시간표 조회가 서로 다른 종류를 답한다"
    )
    assert restored.setpoint_c is None
    assert restored.rule == rule


def test_the_returned_entity_comes_from_the_stored_row(engine):
    """좌표의 존 축은 **인자**가 정한다 — 엔티티가 든 `zone_id` 가 아니다.

    엔티티 값을 쓰면 경계 술어를 통과한 호출이 잠근 존 밖에 행을 저장한다.
    """
    repo = _repo(engine)

    created = repo.create(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        schedule=_schedule(1, time(7, 0), 23, zone_id=OTHER_ZONE_ID),
    )

    assert created is not None
    assert created.zone_id == ZONE_ID
    assert _rows(engine, ZONE_ID) == [(1, time(7, 0), 23)]
    assert _rows(engine, OTHER_ZONE_ID) == []


def test_find_all_orders_by_the_coordinate_not_by_insertion(engine):
    """정렬을 저장소가 진다 — 넣은 차례가 뒤죽박죽이어도 좌표 순으로 돌아온다."""
    repo = _repo(engine)
    _seed_switches(
        repo,
        _schedule(7, time(9, 0), 23),
        _schedule(1, time(20, 0), None),
        _schedule(1, time(7, 0), 23),
    )

    listed = repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)
    assert [(s.iso_weekday, s.at) for s in listed] == [
        (1, time(7, 0)),
        (1, time(20, 0)),
        (7, time(9, 0)),
    ]


# ---------------------------------------------------------------------------- #
# 세우기 — 없던 좌표에 하나                                                       #
# ---------------------------------------------------------------------------- #


def test_create_touches_only_the_target_zone(engine):
    """같은 매장의 형제 존은 안 건드린다 — 좌표의 존 축이 인자 하나다."""
    repo = _repo(engine)
    repo.create(
        store_id=STORE_ID, zone_id=OTHER_ZONE_ID, schedule=_schedule(2, time(8, 0), 22, zone_id=OTHER_ZONE_ID)
    )

    repo.create(store_id=STORE_ID, zone_id=ZONE_ID, schedule=_schedule(2, time(8, 0), 23))

    assert _rows(engine, OTHER_ZONE_ID) == [(2, time(8, 0), 22)]
    assert _rows(engine, ZONE_ID) == [(2, time(8, 0), 23)]


def test_creating_on_a_taken_coordinate_raises_value_error_and_writes_nothing(engine):
    """이미 있는 좌표면 `ValueError` 다 — **`IntegrityError` 가 아니다.**

    선판정(`_taken`)이 존 락 안에서 PK 앞을 막는다. 판정이 빠져 PK 까지 가면 그 트랜잭션은
    그 자리에서 못 쓰게 되고(주변 `UnitOfWork` 경계까지 함께) 잡아도 되살아나지 않는다.
    그리고 저장돼 있던 값은 그대로다 — 실패한 세움이 남의 값을 덮지 않는다.
    """
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23))

    with pytest.raises(ValueError):
        repo.create(store_id=STORE_ID, zone_id=ZONE_ID, schedule=_schedule(1, time(7, 0), 25))

    assert _rows(engine, ZONE_ID) == [(1, time(7, 0), 23)]


def test_the_create_callback_decides_the_stored_value(engine):
    """세울 값을 콜백이 정하면 **그 값이 저장된다** — 받은 엔티티의 값이 아니다.

    존 락을 잡은 뒤에 값을 정해야 하는 호출자가 있다(피드백 접수: 재료가 앞선 전환점의
    값이라 락 밖에서 읽으면 그 사이의 편집을 못 본다). 콜백이 안 불리면 그 호출자는 끄기로
    선 전환점을 저장하게 된다.
    """
    repo = _repo(engine)

    created = repo.create(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        schedule=_schedule(1, time(7, 0), None),
        mutate=lambda s: _with(s, setpoint_c=24),
    )

    assert created.setpoint_c == 24
    assert _rows(engine, ZONE_ID) == [(1, time(7, 0), 24)]


def test_a_create_callback_that_raises_stops_before_the_insert(engine):
    """콜백이 예외를 내면 INSERT 는 발행되지 않는다 — `update` 의 콜백과 같은 자리다."""
    repo = _repo(engine)

    with pytest.raises(ValueError):
        repo.create(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            schedule=_schedule(1, time(7, 0), None),
            mutate=lambda s: _with(s, setpoint_c=99),
        )

    assert _rows(engine, ZONE_ID) == []


# ---------------------------------------------------------------------------- #
# 메모 — 전환점에 붙는 nullable text 한 칸                                        #
# ---------------------------------------------------------------------------- #


def test_the_memo_round_trips_through_the_store(engine):
    """적은 문장이 행에 그대로 앉고 조회로 그대로 돌아온다."""
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23, memo="점심 손님 몰릴 때라 1도 낮춤"))

    listed = repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)

    assert [(s.at, s.setpoint_c, s.memo) for s in listed] == [
        (time(7, 0), 23, "점심 손님 몰릴 때라 1도 낮춤")
    ]
    assert _memos(engine, ZONE_ID) == [(1, time(7, 0), "점심 손님 몰릴 때라 1도 낮춤")]


def test_a_switch_saved_without_a_memo_reads_back_as_none(engine):
    """안 적은 전환점이 정상이고, 그 뜻이 NULL 이다."""
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23))

    listed = repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)

    assert listed[0].memo is None
    assert _memos(engine, ZONE_ID) == [(1, time(7, 0), None)]


def test_editing_only_the_memo_leaves_the_setpoint_alone(engine):
    """메모만 고치는 콜백은 설정 온도도 좌표도 안 건드린다."""
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23, memo="처음 적은 까닭"))

    updated = repo.update(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        iso_weekday=1,
        at=time(7, 0),
        mutate=lambda s: _with(s, memo="손님이 춥다고 해서 그대로 둠"),
    )

    assert updated is not None
    assert (updated.iso_weekday, updated.at, updated.setpoint_c) == (1, time(7, 0), 23)
    assert updated.memo == "손님이 춥다고 해서 그대로 둠"
    assert _rows(engine, ZONE_ID) == [(1, time(7, 0), 23)]
    assert _memos(engine, ZONE_ID) == [(1, time(7, 0), "손님이 춥다고 해서 그대로 둠")]


def test_clearing_the_memo_actually_empties_the_column(engine):
    """`None` 대입이 적혀 있던 문장을 지운다 — SET 절에서 빠지면 옛 문장이 그대로 남는다."""
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23, memo="처음 적은 까닭"))

    repo.update(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        iso_weekday=1,
        at=time(7, 0),
        mutate=lambda s: _with(s, memo=None),
    )

    assert _memos(engine, ZONE_ID) == [(1, time(7, 0), None)]


def test_a_moved_switch_carries_its_memo(engine):
    """좌표를 옮겨도 그 전환점에 적힌 까닭은 따라간다 — 메모가 좌표에 붙어서다."""
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23, memo="오픈 10분 전부터 돌림"))

    repo.update(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        iso_weekday=1,
        at=time(7, 0),
        mutate=lambda s: _with(s, at=time(6, 50)),
    )

    assert _memos(engine, ZONE_ID) == [(1, time(6, 50), "오픈 10분 전부터 돌림")]


# ---------------------------------------------------------------------------- #
# 고치기 — 값과 좌표를 한 슬롯이 진다                                              #
# ---------------------------------------------------------------------------- #


def test_update_changes_the_value_in_place(engine):
    """값만 바꾸는 콜백은 좌표를 안 건드린다 — 형제 전환점도 그대로다."""
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23), _schedule(1, time(14, 30), 25))

    updated = repo.update(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        iso_weekday=1,
        at=time(7, 0),
        mutate=lambda s: _with(s, setpoint_c=26),
    )

    assert updated is not None
    assert (updated.iso_weekday, updated.at, updated.setpoint_c) == (1, time(7, 0), 26)
    assert _rows(engine, ZONE_ID) == [(1, time(7, 0), 26), (1, time(14, 30), 25)]


def test_update_flipping_to_off_round_trips_the_stored_kind(engine):
    """설정 온도가 있던 전환점을 끄기로 바꾸는 왕복 — 반환 엔티티만 보면 안 잡힌다.

    S3 — `kind` 는 독립 필드라 `_with` 가 `setpoint_c=None` 에서 `kind=OFF` 를 스스로
    고른 새 인스턴스를 돌려준다(`ZoneSchedule.of_value` 와 같은 규칙). 실제로 재야 하는
    것은 `UPDATE` 의 SET 절에 그 `kind` 가 실제로 실렸는가다 — 빠지면 옛 값(`SETPOINT`)이
    남아 새 행이 `kind='SETPOINT' AND setpoint_c IS NULL` 이 되고,
    `ck_zone_schedules_kind_value` 위반으로 `CheckViolation` 500 이 난다.
    """
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23))

    updated = repo.update(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        iso_weekday=1,
        at=time(7, 0),
        mutate=lambda s: _with(s, setpoint_c=None),
    )

    assert updated is not None
    assert updated.setpoint_c is None
    assert _kinds(engine, ZONE_ID) == [(1, time(7, 0), "OFF")]


def test_update_changing_a_setpoint_switch_into_a_rule_round_trips_the_stored_kind_and_rule(engine):
    """설정 온도로 서 있던 행을 규칙으로 바꾸는 왕복 — **C3-b·C4 의 UPDATE 갈래**.

    C3-b·C4 가 실은 것은 `create` 경로였다(`test_a_rule_switch_round_trips_as_rule_not_off`).
    이 판이 여는 것은 **기존 행을 규칙으로 바꾸는** 편집이라 다른 SQL 경로다 — `create`
    는 INSERT 한 번이지만 `update` 는 옛 값을 지우고 새 값을 SET 절에 싣는다. `setpoint_c`
    를 `NULL` 로 되돌리면서 동시에 `kind` 를 `RULE` 로, `rule` 을 값으로 채우는 SET 절
    세 칸이 한 문장에서 함께 나가야 한다 — 하나라도 빠지면 `ck_zone_schedules_kind_value`
    위반으로 번역 없는 `CheckViolation` 500 이 난다(반환 엔티티만 보면 그 위반은 안 보인다
    — SET 절이 실제로 나갔는지는 되읽어야 안다).
    """
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23))
    rule = ZoneScheduleRule.model_validate(
        {
            "rules": [
                {
                    "id": "high-temp",
                    "comparison": "AT_LEAST",
                    "threshold_c": 25,
                    "action": "SETPOINT",
                    "setpoint_c": 23,
                }
            ]
        }
    )

    updated = repo.update(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        iso_weekday=1,
        at=time(7, 0),
        mutate=lambda s: _with(s, setpoint_c=None, rule=rule),
    )

    assert updated is not None
    assert updated.kind is ScheduleKind.RULE
    assert updated.setpoint_c is None
    assert updated.rule == rule

    # 반환 엔티티가 아니라 **되읽어서** 재확인한다 — SET 절 누락은 반환값만 보면 안 잡힌다.
    reread = repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)
    assert len(reread) == 1
    restored = reread[0]
    assert restored.kind is ScheduleKind.RULE, (
        f"UPDATE 뒤 kind 가 {restored.kind} 로 남았다 — SET 절에서 kind 갱신이 빠졌다"
    )
    assert restored.setpoint_c is None
    assert restored.rule == rule
    assert _kinds(engine, ZONE_ID) == [(1, time(7, 0), "RULE")]


def test_update_moves_the_row_when_the_callback_moves_the_coordinate(engine):
    """콜백이 `at` 을 바꾸면 **행이 옮겨지고 PK 도 따라간다** — 옛 좌표는 사라진다.

    지우고 다시 세우는 것으로 대신하지 않는다. 그러면 같은 사건이 이력 두 줄이 되어
    되돌리기가 한 번에 못 읽는다(포트 docstring). 행이 늘지 않는 것까지 함께 재는
    이유는, UPDATE 대신 INSERT 가 나갔다면 옛 행이 남아 유령 전환점이 서기 때문이다.
    """
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23))

    moved = repo.update(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        iso_weekday=1,
        at=time(7, 0),
        mutate=lambda s: _with(s, at=time(6, 50)),
    )

    assert moved is not None
    assert (moved.iso_weekday, moved.at, moved.setpoint_c) == (1, time(6, 50), 23)
    assert _rows(engine, ZONE_ID) == [(1, time(6, 50), 23)]


def test_update_moves_across_the_weekday_axis_too(engine):
    """요일도 좌표다 — `iso_weekday` 를 바꾸면 그 축으로도 옮겨진다."""
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23))

    moved = repo.update(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        iso_weekday=1,
        at=time(7, 0),
        mutate=lambda s: _with(s, iso_weekday=6),
    )

    assert moved is not None
    assert _rows(engine, ZONE_ID) == [(6, time(7, 0), 23)]


def test_update_moving_onto_a_taken_coordinate_raises_value_error_and_writes_nothing(engine):
    """옮길 자리가 차 있으면 `ValueError` 이고 **두 행 다 그대로다.**

    선판정이 UPDATE 앞에 서므로 옮긴 자리의 값이 덮이지 않고, 옛 좌표의 행도 안 사라진다.
    """
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23), _schedule(1, time(14, 30), 25))

    with pytest.raises(ValueError):
        repo.update(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            iso_weekday=1,
            at=time(7, 0),
            mutate=lambda s: _with(s, at=time(14, 30)),
        )

    assert _rows(engine, ZONE_ID) == [(1, time(7, 0), 23), (1, time(14, 30), 25)]


def test_update_on_a_missing_coordinate_returns_none(engine):
    """없는 좌표면 `None` 이다 — 존은 있어도 그 자리에 전환점이 없다."""
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23))

    assert (
        repo.update(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            iso_weekday=2,
            at=time(7, 0),
            mutate=lambda s: _with(s, setpoint_c=26),
        )
        is None
    )
    assert _rows(engine, ZONE_ID) == [(1, time(7, 0), 23)]


def test_a_callback_that_breaks_the_value_rule_stops_before_the_update(engine):
    """범위 밖 값은 **새 인스턴스 구성이** 거절하고 UPDATE 는 발행되지 않는다.

    저장소가 그 판정의 사본을 SET 절에 두지 않는다는 뜻이다 — 무엇이 옳은지는
    `ZoneSchedule` 의 필드 검증 하나가 정한다. S3 부터 그 모델은 `frozen=True` 라 제자리
    대입이 없고, 콜백(`_with`)이 범위 밖 값으로 새 인스턴스를 만들려 하면 생성자가 그
    자리에서 거절한다.
    """
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23))

    with pytest.raises(ValueError):
        repo.update(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            iso_weekday=1,
            at=time(7, 0),
            mutate=lambda s: _with(s, setpoint_c=99),
        )

    assert _rows(engine, ZONE_ID) == [(1, time(7, 0), 23)]


# ---------------------------------------------------------------------------- #
# 지우기                                                                         #
# ---------------------------------------------------------------------------- #


def test_delete_removes_only_that_coordinate(engine):
    """지운 것은 그 한 점뿐이다 — 형제 전환점은 남는다.

    지운 행을 **그 문장이 되읽어 준다**(`RETURNING`) — 창구는 그 값을 이력의 `before_c` 로
    싣는다. 실 DB 로 재는 자리다: 되읽기가 지우기와 같은 문장이라야 그 사이에 창이 없다.
    """
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23), _schedule(1, time(14, 30), None))

    removed = repo.delete(store_id=STORE_ID, zone_id=ZONE_ID, iso_weekday=1, at=time(7, 0))

    assert (removed.iso_weekday, removed.at, removed.setpoint_c) == (1, time(7, 0), 23)
    assert _rows(engine, ZONE_ID) == [(1, time(14, 30), None)]


def test_deleting_a_missing_coordinate_is_none(engine):
    """없는 좌표는 `None` 이다 — 부재는 부재이고 예외로 올리지 않는다."""
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23))

    assert repo.delete(store_id=STORE_ID, zone_id=ZONE_ID, iso_weekday=1, at=time(9, 0)) is None
    assert _rows(engine, ZONE_ID) == [(1, time(7, 0), 23)]


# ---------------------------------------------------------------------------- #
# 매장 경계 — `zones` 조인으로만 걸린다                                            #
# ---------------------------------------------------------------------------- #


def test_find_all_does_not_cross_the_store_boundary(engine):
    """남의 매장 존의 시간표는 0행이다 — 그 존에 행이 실재해도 그렇다."""
    repo = _repo(engine)
    repo.create(
        store_id=OTHER_STORE_ID,
        zone_id=FOREIGN_ZONE_ID,
        schedule=_schedule(1, time(7, 0), 23, zone_id=FOREIGN_ZONE_ID),
    )

    assert repo.find_all(store_id=STORE_ID, zone_id=FOREIGN_ZONE_ID) == []
    # 대조군 — 제 매장으로 물으면 보인다. 없어야 할 것이 없는 게 아니라 경계가 막은 것이다.
    assert len(repo.find_all(store_id=OTHER_STORE_ID, zone_id=FOREIGN_ZONE_ID)) == 1


def test_create_on_a_foreign_zone_writes_nothing(engine):
    """남의 매장 존이면 **아무것도 저장되지 않고** `None` 이다 — 락 SELECT 가 0행이라서다.

    락이 INSERT 뒤에 있었다면 여기서 남의 존에 행이 먼저 저장된 뒤에 거절이 나갔을 것이다.
    """
    repo = _repo(engine)
    repo.create(
        store_id=OTHER_STORE_ID,
        zone_id=FOREIGN_ZONE_ID,
        schedule=_schedule(1, time(7, 0), 23, zone_id=FOREIGN_ZONE_ID),
    )

    assert (
        repo.create(
            store_id=STORE_ID,
            zone_id=FOREIGN_ZONE_ID,
            schedule=_schedule(3, time(12, 0), 25, zone_id=FOREIGN_ZONE_ID),
        )
        is None
    )
    assert _rows(engine, FOREIGN_ZONE_ID) == [(1, time(7, 0), 23)]


def test_create_on_a_missing_zone_writes_nothing(engine):
    """없는 존도 같은 결과다 — 부재와 타 매장을 가르지 않는 것이 이 층의 계약이다."""
    repo = _repo(engine)

    assert (
        repo.create(
            store_id=STORE_ID,
            zone_id=ABSENT_ZONE_ID,
            schedule=_schedule(1, time(7, 0), 23, zone_id=ABSENT_ZONE_ID),
        )
        is None
    )
    assert _rows(engine, ABSENT_ZONE_ID) == []


def test_update_on_a_foreign_zone_changes_nothing(engine):
    """남의 매장 존의 전환점은 **못 고친다** — 좌표가 실재해도 `None` 이다."""
    repo = _repo(engine)
    repo.create(
        store_id=OTHER_STORE_ID,
        zone_id=FOREIGN_ZONE_ID,
        schedule=_schedule(1, time(7, 0), 23, zone_id=FOREIGN_ZONE_ID),
    )

    assert (
        repo.update(
            store_id=STORE_ID,
            zone_id=FOREIGN_ZONE_ID,
            iso_weekday=1,
            at=time(7, 0),
            mutate=lambda s: _with(s, setpoint_c=30),
        )
        is None
    )
    assert _rows(engine, FOREIGN_ZONE_ID) == [(1, time(7, 0), 23)]


def test_delete_on_a_foreign_zone_removes_nothing(engine):
    """남의 매장 존의 전환점은 **못 지운다** — 좌표가 실재해도 `None` 이다."""
    repo = _repo(engine)
    repo.create(
        store_id=OTHER_STORE_ID,
        zone_id=FOREIGN_ZONE_ID,
        schedule=_schedule(1, time(7, 0), 23, zone_id=FOREIGN_ZONE_ID),
    )

    assert repo.delete(store_id=STORE_ID, zone_id=FOREIGN_ZONE_ID, iso_weekday=1, at=time(7, 0)) is None
    assert _rows(engine, FOREIGN_ZONE_ID) == [(1, time(7, 0), 23)]


# ---------------------------------------------------------------------------- #
# FK 거동 — 존이 사라지면 시간표도 함께 간다                                        #
# ---------------------------------------------------------------------------- #


def test_deleting_the_zone_cascades_to_its_switches(engine):
    """존을 지우면 그 존의 전환점이 함께 사라진다 — 시간표 쪽 FK 가 `CASCADE` 다.

    이력(`zone_schedule_changes`)이 `NO ACTION` 으로 존 삭제를 **막는** 것과 갈리는
    자리다. 전환점은 존에 매달린 부품이라 존이 없으면 뜻이 없고, 되돌릴 값은 이력이 든다.
    """
    repo = _repo(engine)
    _seed_switches(repo, _schedule(1, time(7, 0), 23), _schedule(2, time(8, 0), 24))

    with engine.begin() as conn:
        conn.execute(text("delete from zones where id = :id"), {"id": str(ZONE_ID)})

    assert _rows(engine, ZONE_ID) == []


# --------------------------------------------------------------------------- #
# 존 락 강도                                                                    #
# --------------------------------------------------------------------------- #

# 락을 쥔 쪽이 커밋을 미루는 시간의 상한. 실제로는 아래 `release` 가 훨씬 먼저 풀어서
# 여기까지 안 간다 — 프로브가 터져 `release` 를 못 놓는 경우의 안전핀이다.
_HOLD_TIMEOUT_SECONDS = 10.0
# 프로브가 "막혔다" 를 말하는 방식. 대기 시간을 재는 대신 **막히면 즉시 에러**로 만든다 —
# 시간을 재면 파이의 부하에 따라 임계값이 흔들리고, 그 흔들림이 곧 깜빡이는 테스트다.
_PROBE_LOCK_TIMEOUT = "400ms"
# 락을 쥔 쪽이 저장하는 전환점. 세 검사가 끝난 뒤 이 값이 남아 있는지로 "락을 쥔 쪽이 이겼다"
# 를 잰다.
_HELD_SWITCH = (1, time(7, 0), 23)


@contextmanager
def _create_holding_the_zone_lock():
    """`create` 를 **존 락을 쥔 지점에서 멈춰 세운 채** 본문을 돌린다.

    지연을 거는 자리는 락 SELECT 직후다. 매칭을 `"FROM zones"` 로 하는 것이 중요하다 —
    `FOR NO KEY UPDATE` 로 매칭하면 강도를 `FOR UPDATE` 로 되돌린 뮤턴트가 지연을 안 받아
    그냥 지나가고, 아래 세 검사가 전부 초록으로 통과한다(형제 파일
    `test_work_order_repository_db.py` 의 `test_w12_...` 가 적어 둔 뮤테이션 규율).
    `create` 가 `zones` 를 읽는 문장은 그 락 SELECT 하나뿐이다.
    """
    lag_engine = create_engine(DB_URL)
    locked = threading.Event()
    release = threading.Event()

    @event.listens_for(lag_engine, "after_cursor_execute")
    def _hold_after_the_zone_lock(conn, cursor, statement, params, context, executemany):
        if "FROM zones" in statement:
            locked.set()
            release.wait(timeout=_HOLD_TIMEOUT_SECONDS)

    failure: list[BaseException] = []

    def _run():
        try:
            PostgresZoneScheduleRepository(sessionmaker(lag_engine)).create(
                store_id=STORE_ID, zone_id=ZONE_ID, schedule=_schedule(*_HELD_SWITCH)
            )
        except BaseException as exc:  # noqa: BLE001 - 스레드 안에서 삼키면 원인이 사라진다
            failure.append(exc)
        finally:
            locked.set()  # 락 SELECT 전에 터졌어도 본문이 영원히 기다리지 않게

    holder = threading.Thread(target=_run)
    holder.start()
    assert locked.wait(timeout=_HOLD_TIMEOUT_SECONDS), "존 락을 잡는 SELECT 가 안 나갔다"
    try:
        yield
    finally:
        release.set()
        holder.join(timeout=_HOLD_TIMEOUT_SECONDS)
        lag_engine.dispose()
    assert not failure, f"락을 쥔 쪽이 터졌다 — {failure[0]!r}"


def _rule(rules_spec: list[dict]) -> ZoneScheduleRule:
    """조건 목록 리터럴에서 `ZoneScheduleRule` 을 세운다 — 규칙 락 테스트 전용 축약."""
    return ZoneScheduleRule.model_validate({"rules": rules_spec})


# 규칙 락 테스트가 씨앗으로 심고 고치는 좌표. 다른 락 테스트의 `_HELD_SWITCH` 와 요일이
# 갈려 있어(`create` 씨앗 좌표 `(1, 07:00)`과 안 겹친다) 두 테스트가 같은 파일 안에서
# 서로의 좌표를 밟지 않는다.
_HELD_RULE_SWITCH_COORDS = (1, time(23, 0))


@contextmanager
def _update_holding_the_zone_lock():
    """`update` 를 **존 락을 쥔 지점에서 멈춰 세운 채** 본문을 돌린다 — 규칙 편집판.

    `_create_holding_the_zone_lock` 과 지연 지점이 같다 — `create`·`update`·`delete` 셋 다
    첫 단계가 `_lock_zone`(`FROM zones`)이라서다(모듈 docstring의 "쓰기 슬롯마다 하나다").
    `RULE` 전용 지름길이 생겨 이 공통 첫 단계를 건너뛰면 여기서 지연이 안 걸려 이 파일이
    바로 그것을 잡는다.

    씨앗 행은 이미 `RULE` 이고(`test_it_still_serializes_a_concurrent_rule_edit_on_the_same_zone`
    가 심는다), 홀더는 그 행을 **다른 규칙 값**으로 고쳐 커밋한다.
    """
    lag_engine = create_engine(DB_URL)
    locked = threading.Event()
    release = threading.Event()

    @event.listens_for(lag_engine, "after_cursor_execute")
    def _hold_after_the_zone_lock(conn, cursor, statement, params, context, executemany):
        if "FROM zones" in statement:
            locked.set()
            release.wait(timeout=_HOLD_TIMEOUT_SECONDS)

    failure: list[BaseException] = []
    winning_rule = _rule(
        [
            {
                "id": "holder-wins",
                "comparison": "AT_LEAST",
                "threshold_c": 25,
                "action": "SETPOINT",
                "setpoint_c": 23,
            }
        ]
    )

    def _run():
        try:
            PostgresZoneScheduleRepository(sessionmaker(lag_engine)).update(
                store_id=STORE_ID,
                zone_id=ZONE_ID,
                iso_weekday=_HELD_RULE_SWITCH_COORDS[0],
                at=_HELD_RULE_SWITCH_COORDS[1],
                mutate=lambda entity: _with(entity, rule=winning_rule),
            )
        except BaseException as exc:  # noqa: BLE001 - 스레드 안에서 삼키면 원인이 사라진다
            failure.append(exc)
        finally:
            locked.set()  # 락 SELECT 전에 터졌어도 본문이 영원히 기다리지 않게

    holder = threading.Thread(target=_run)
    holder.start()
    assert locked.wait(timeout=_HOLD_TIMEOUT_SECONDS), "존 락을 잡는 SELECT 가 안 나갔다"
    try:
        yield winning_rule
    finally:
        release.set()
        holder.join(timeout=_HOLD_TIMEOUT_SECONDS)
        lag_engine.dispose()
    assert not failure, f"락을 쥔 쪽이 터졌다 — {failure[0]!r}"


@contextmanager
def _probe_engine():
    """막히면 기다리지 않고 바로 에러를 내는 엔진 — "줄 섰나" 를 결정적으로 가른다."""
    probe = create_engine(DB_URL, connect_args={"options": f"-c lock_timeout={_PROBE_LOCK_TIMEOUT}"})
    try:
        yield probe
    finally:
        probe.dispose()


class TestTheZoneLockStrength:
    """`FOR NO KEY UPDATE` 가 무엇을 막고 무엇을 안 막는지 — 실 Postgres 로만 보이는 자리.

    단위 계약 테스트는 *"그 강도가 렌더된다"* 까지만 잰다. 강도를 바꾸는 변경이 안전한지는
    행 락 충돌표가 정하고, 그 표를 여기서 실물로 확인한다. 앞 셋 중 하나라도 뒤집히면 강도
    선택의 근거(두 저장소 모듈 docstring 의 "락 강도" 절)가 거짓이 된다.

    **넷째(`test_it_still_serializes_a_concurrent_rule_edit_on_the_same_zone`, S5)는
    강도가 아니라 경로를 잰다** — `RULE`(S3~S4)도 `create`·`delete` 와 같은 `update` 슬롯을
    지나 이 락을 공유하는지, 별도 지름길로 새지 않았는지를 확인한다.
    """

    def test_it_does_not_block_a_child_foreign_key_insert(self, engine):
        """같은 존 자식 INSERT 가 **안 막힌다** — 강도를 낮춘 이유 그 자체다.

        `FOR UPDATE` 였을 때 이 INSERT 는 시간표 쓰기가 커밋될 때까지 줄을 섰고, 그 대기가
        피드백 경로(`create_feedback_usecase`: `comfort_feedback` INSERT → 같은
        `UnitOfWork` 안의 시간표 조정)에서 KEY SHARE 승격끼리 맞물려 `DeadlockDetected`
        → 무번역 500 이 됐다.
        """
        with _create_holding_the_zone_lock():
            with _probe_engine() as probe, probe.begin() as conn:
                conn.execute(
                    text(
                        "insert into comfort_feedback (id, store_id, member_id, feedback_type, zone_id)"
                        " values (:id, :store_id, :member_id, 'STEP_DOWN', :zone_id)"
                    ),
                    {
                        "id": str(uuid4()),
                        "store_id": str(STORE_ID),
                        "member_id": str(MEMBER_ID),
                        "zone_id": str(ZONE_ID),
                    },
                )

    def test_it_still_serializes_a_concurrent_write_on_the_same_zone(self, engine):
        """같은 존의 쓰기 둘은 **여전히 줄 선다** — `FOR NO KEY UPDATE` 끼리는 충돌한다.

        안 서면 좌표 충돌 선판정(`_taken`)과 뒤따르는 문장 사이에 창이 생긴다. 둘이 같은
        좌표를 노리면 뒤엣것이 "비었다" 를 본 뒤 PK 위반으로 무번역 500 이 되고, 그때
        트랜잭션은 되살아나지 않는다.
        """
        with _create_holding_the_zone_lock():
            with _probe_engine() as probe:
                with pytest.raises(OperationalError) as exc:
                    PostgresZoneScheduleRepository(sessionmaker(probe)).create(
                        store_id=STORE_ID, zone_id=ZONE_ID, schedule=_schedule(2, time(9, 0), 24)
                    )
        assert "lock timeout" in str(exc.value).lower(), (
            f"줄을 선 것이 아니라 다른 이유로 터졌다 — {exc.value}"
        )

    def test_it_still_blocks_a_concurrent_zone_delete(self, engine):
        """존 삭제는 **여전히 막힌다** — `DELETE` 가 그 행에 잡는 강도가 `FOR UPDATE` 라서다.

        안 막히면 잠긴 존이 쓰기 도중에 사라지고, 뒤따르는 INSERT 가 FK 위반으로 무번역
        500 이 된다.
        """
        with _create_holding_the_zone_lock():
            with _probe_engine() as probe:
                with pytest.raises(OperationalError) as exc:
                    with probe.begin() as conn:
                        conn.execute(text("delete from zones where id = :id"), {"id": str(ZONE_ID)})
        assert "lock timeout" in str(exc.value).lower(), f"막힌 것이 아니라 다른 이유로 터졌다 — {exc.value}"
        assert _rows(engine, ZONE_ID) == [_HELD_SWITCH], (
            "존이 지워졌거나 세움이 되감겼다 — 락을 쥔 쪽이 이겨야 한다"
        )

    def test_it_still_serializes_a_concurrent_rule_edit_on_the_same_zone(self, engine):
        """**S5 C1** — 규칙 편집도 같은 존 락을 탄다. 동시에 들어온 두 규칙 편집이 줄을 선다.

        위 두 검사는 `RULE`(S3~S4)이 서기 전에 `create` 하나로 직렬화를 쟀다 — 쓰기 셋이
        `_lock_zone` 을 공유해서 그것으로 충분했다. 이 테스트는 그 공유 경로를 `RULE` 전용
        `update` 편집으로 다시 잰다 — `RULE` 판정·조회에 별도 지름길이 생겨 이 공통 첫
        단계를 건너뛰면, 좌표가 그대로인 두 규칙 편집 사이에 PK 충돌조차 없어(SET 절만
        다시 쓰는 통짜 UPDATE 다) 뒤엣것이 앞엣것을 조용히 덮어써도 `IntegrityError` 조차
        안 난다 — 아무도 못 챈다.
        """
        repo = _repo(engine)
        seed = ZoneSchedule(
            zone_id=ZONE_ID,
            iso_weekday=_HELD_RULE_SWITCH_COORDS[0],
            at=_HELD_RULE_SWITCH_COORDS[1],
            kind=ScheduleKind.RULE,
            setpoint_c=None,
            rule=_rule(
                [
                    {
                        "id": "seed",
                        "comparison": "AT_MOST",
                        "threshold_c": 22,
                        "action": "OFF",
                        "setpoint_c": None,
                    }
                ]
            ),
        )
        repo.create(store_id=STORE_ID, zone_id=ZONE_ID, schedule=seed)
        losing_rule = _rule(
            [
                {
                    "id": "loser-must-not-land",
                    "comparison": "AT_MOST",
                    "threshold_c": 20,
                    "action": "OFF",
                    "setpoint_c": None,
                }
            ]
        )

        with _update_holding_the_zone_lock() as winning_rule:
            with _probe_engine() as probe:
                with pytest.raises(OperationalError) as exc:
                    PostgresZoneScheduleRepository(sessionmaker(probe)).update(
                        store_id=STORE_ID,
                        zone_id=ZONE_ID,
                        iso_weekday=_HELD_RULE_SWITCH_COORDS[0],
                        at=_HELD_RULE_SWITCH_COORDS[1],
                        mutate=lambda entity: _with(entity, rule=losing_rule),
                    )
        assert "lock timeout" in str(exc.value).lower(), (
            f"줄을 선 것이 아니라 다른 이유로 터졌다 — {exc.value}"
        )

        # 뒤쳐진 편집은 존 락 SELECT 단계에서 막혀 UPDATE 문장 자체를 못 냈다 — 홀더가
        # 커밋한 규칙이 그대로 남아야 한다. 두 규칙이 뒤섞이거나 뒤엣것이 이긴 어긋난
        # 상태가 저장되지 않는다는 것이 이 테스트가 보이는 것이다.
        listed = repo.find_all(store_id=STORE_ID, zone_id=ZONE_ID)
        assert len(listed) == 1
        assert listed[0].kind is ScheduleKind.RULE
        assert listed[0].rule == winning_rule, (
            f"규칙 편집이 존 락을 안 거쳤다 — 저장된 값이 홀더의 것과 다르다: {listed[0].rule!r}"
        )
