"""`zone_schedule_change_service` 단위 테스트 — 이력을 되짚어 이전 모양을 세운다.

여기서 재는 것은 **되짚기 셋이 실제로 다른가**다. `kind` 를 안 보고 한 갈래로 처리하면
`CREATED` 를 무를 때 좌표가 남고 `DELETED` 를 무를 때 되세워지지 않는데, 그 둘이 조용히
어긋나면 되돌리기가 "성공" 을 내면서 시간표를 원래 모양으로 못 돌린다.

여기서 안 재는 것: 창구의 순서·거절(`test_zone_schedule_change_usecases.py`).
"""

from datetime import datetime, time, timezone
from uuid import uuid4

import pytest

from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange
from app.core.domain.services.zone import zone_schedule_change_service

NOW = datetime(2026, 8, 21, 9, 0, 0, tzinfo=timezone.utc)
MON = 1
ZONE_ID = uuid4()
STORE_ID = uuid4()
GROUP_ID = uuid4()


def _switch(at: time, setpoint_c: int | None) -> ZoneSchedule:
    return ZoneSchedule(zone_id=ZONE_ID, iso_weekday=MON, at=at, setpoint_c=setpoint_c)


def _change(
    at: time,
    kind: ScheduleChangeKind,
    before_c: int | None,
    after_c: int | None,
) -> ZoneScheduleChange:
    return ZoneScheduleChange(
        id=uuid4(),
        group_id=GROUP_ID,
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        iso_weekday=MON,
        at=at,
        kind=kind,
        before_c=before_c,
        after_c=after_c,
        cause=ScheduleChangeCause.OPERATOR,
        created_at=NOW,
    )


def test_updated_는_그_좌표를_옛_값으로_되돌린다():
    schedules = [_switch(time(7, 0), 24), _switch(time(20, 0), None)]
    changes = [_change(time(7, 0), ScheduleChangeKind.UPDATED, before_c=23, after_c=24)]

    restored = zone_schedule_change_service.switches_before(ZONE_ID, schedules, changes)

    assert [(s.at, s.setpoint_c) for s in restored] == [(time(7, 0), 23), (time(20, 0), None)]


def test_created_는_그_좌표를_뺀다():
    """없던 자리에 선 전환점이니 이전 모양에는 없었다."""
    schedules = [_switch(time(7, 0), 23), _switch(time(14, 30), 25)]
    changes = [_change(time(14, 30), ScheduleChangeKind.CREATED, before_c=None, after_c=25)]

    restored = zone_schedule_change_service.switches_before(ZONE_ID, schedules, changes)

    assert [(s.at, s.setpoint_c) for s in restored] == [(time(7, 0), 23)]


def test_deleted_는_그_좌표를_되세운다():
    """지금 목록에 없는 좌표라 `UPDATED` 와 갈리는 자리다."""
    schedules = [_switch(time(7, 0), 23)]
    changes = [_change(time(20, 0), ScheduleChangeKind.DELETED, before_c=22, after_c=None)]

    restored = zone_schedule_change_service.switches_before(ZONE_ID, schedules, changes)

    assert [(s.at, s.setpoint_c) for s in restored] == [(time(7, 0), 23), (time(20, 0), 22)]
    assert {s.zone_id for s in restored} == {ZONE_ID}


def test_되세운_끄기_전환점도_살아난다():
    """`before_c` 가 None 인 `DELETED` 는 *"끄기 전환점을 지웠다"* 이고, 되짚으면 다시 끄기다."""
    changes = [_change(time(20, 0), ScheduleChangeKind.DELETED, before_c=None, after_c=None)]

    restored = zone_schedule_change_service.switches_before(ZONE_ID, [], changes)

    assert [(s.at, s.setpoint_c) for s in restored] == [(time(20, 0), None)]


def test_묶음_전체가_한_번에_되짚힌다():
    """확장이 만든 묶음은 좌표 여럿이다 — 하나만 되짚으면 나머지가 밀린 채 남는다."""
    schedules = [_switch(time(7, 0), 24), _switch(time(16, 0), 24), _switch(time(20, 0), None)]
    changes = [
        _change(time(7, 0), ScheduleChangeKind.UPDATED, before_c=23, after_c=24),
        _change(time(16, 0), ScheduleChangeKind.UPDATED, before_c=23, after_c=24),
    ]

    restored = zone_schedule_change_service.switches_before(ZONE_ID, schedules, changes)

    assert [(s.at, s.setpoint_c) for s in restored] == [
        (time(7, 0), 23),
        (time(16, 0), 23),
        (time(20, 0), None),
    ]


def test_결과는_좌표_오름차순이다():
    schedules = [_switch(time(20, 0), None), _switch(time(7, 0), 24)]
    changes = [_change(time(16, 0), ScheduleChangeKind.DELETED, before_c=23, after_c=None)]

    restored = zone_schedule_change_service.switches_before(ZONE_ID, schedules, changes)

    assert [s.at for s in restored] == [time(7, 0), time(16, 0), time(20, 0)]


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        (ScheduleChangeKind.CREATED, ScheduleChangeKind.DELETED),
        (ScheduleChangeKind.DELETED, ScheduleChangeKind.CREATED),
        (ScheduleChangeKind.UPDATED, ScheduleChangeKind.UPDATED),
    ],
)
def test_무르는_동작의_어휘는_생성과_삭제가_뒤집힌다(kind, expected):
    """원본의 `kind` 를 그대로 베끼면 추적 목록이 거꾸로 읽힌다."""
    assert zone_schedule_change_service.undoing_kind(kind) is expected
