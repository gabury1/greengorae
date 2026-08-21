"""`zone_schedule_change_service` 단위 테스트 — 이력과 시간표 사이를 양쪽으로 옮긴다.

여기서 재는 것은 둘이다.

- **되짚기 셋이 실제로 다른가**(`switches_before`). `kind` 를 안 보고 한 갈래로 처리하면
  `CREATED` 를 무를 때 좌표가 남고 `DELETED` 를 무를 때 되세워지지 않는데, 그 둘이 조용히
  어긋나면 되돌리기가 "성공" 을 내면서 시간표를 원래 모양으로 못 돌린다.
- **대조가 바뀐 좌표만 고르는가**(`switch_diffs`). 통짜 교체라 안 바뀐 좌표까지 이력이 되면
  저장 한 번이 여섯 줄을 쌓고, 되돌리기가 *"이 저장을 무른다"* 가 아니라 *"그때 화면에 있던
  것 전부로 되돌린다"* 가 된다.

여기서 안 재는 것: 창구의 순서·거절(`test_zone_schedule_change_usecases.py` ·
`test_zone_schedule_usecases.py`).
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


# ---------------------------------------------------------------------------
# 대조 — 무엇이 이력이 되는가
# ---------------------------------------------------------------------------

TUE = 2


def _switch_on(iso_weekday: int, at: time, setpoint_c: int | None) -> ZoneSchedule:
    return ZoneSchedule(zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c)


def _rows(diffs) -> list[tuple]:
    return [(d.iso_weekday, d.at, d.kind, d.before_c, d.after_c) for d in diffs]


def test_새_목록에만_있는_좌표는_CREATED():
    diffs = zone_schedule_change_service.switch_diffs([], [_switch(time(7, 0), 23)])

    assert _rows(diffs) == [(MON, time(7, 0), ScheduleChangeKind.CREATED, None, 23)]


def test_값이_다르면_UPDATED():
    diffs = zone_schedule_change_service.switch_diffs([_switch(time(7, 0), 23)], [_switch(time(7, 0), 25)])

    assert _rows(diffs) == [(MON, time(7, 0), ScheduleChangeKind.UPDATED, 23, 25)]


def test_옛_목록에만_있는_좌표는_DELETED():
    diffs = zone_schedule_change_service.switch_diffs([_switch(time(7, 0), 23)], [])

    assert _rows(diffs) == [(MON, time(7, 0), ScheduleChangeKind.DELETED, 23, None)]


def test_같은_값이_다시_앉은_좌표는_행이_없다():
    """통짜 교체라 매번 다시 앉지만 그것은 변경이 아니다 — 남기면 이력이 소음이 된다."""
    switches = [_switch(time(7, 0), 23), _switch(time(20, 0), None)]

    diffs = zone_schedule_change_service.switch_diffs(switches, list(switches))

    assert diffs == []


def test_빈_목록끼리는_빈_목록이다():
    assert zone_schedule_change_service.switch_diffs([], []) == []


def test_전멸은_옛_좌표_전부가_DELETED_다():
    """빈 목록 저장은 *"전부 지운다"* 는 뜻이다 — 그 전부가 이력에 남아야 무를 수 있다."""
    before = [_switch(time(7, 0), 23), _switch(time(16, 0), 24), _switch(time(20, 0), None)]

    diffs = zone_schedule_change_service.switch_diffs(before, [])

    assert _rows(diffs) == [
        (MON, time(7, 0), ScheduleChangeKind.DELETED, 23, None),
        (MON, time(16, 0), ScheduleChangeKind.DELETED, 24, None),
        (MON, time(20, 0), ScheduleChangeKind.DELETED, None, None),
    ]


def test_끄기로_바뀐_것은_UPDATED_지_DELETED_가_아니다():
    """`after_c` 가 둘 다 비어 있어 `kind` 가 없으면 두 사실이 한 행으로 뭉친다."""
    diffs = zone_schedule_change_service.switch_diffs([_switch(time(7, 0), 23)], [_switch(time(7, 0), None)])

    assert _rows(diffs) == [(MON, time(7, 0), ScheduleChangeKind.UPDATED, 23, None)]


def test_끄기에서_켜기로도_UPDATED_다():
    """`before_c` 가 비어 있어도 좌표가 양쪽에 있으면 `CREATED` 가 아니다."""
    diffs = zone_schedule_change_service.switch_diffs([_switch(time(7, 0), None)], [_switch(time(7, 0), 23)])

    assert _rows(diffs) == [(MON, time(7, 0), ScheduleChangeKind.UPDATED, None, 23)]


def test_대조_결과도_좌표_오름차순이다():
    """형제 함수와 같은 규약이다 — 되돌리기 화면이 시간표와 같은 차례로 그린다."""
    before = [_switch_on(TUE, time(7, 0), 23), _switch(time(20, 0), 24)]
    after = [_switch(time(7, 0), 22)]

    diffs = zone_schedule_change_service.switch_diffs(before, after)

    assert [(d.iso_weekday, d.at) for d in diffs] == [
        (MON, time(7, 0)),
        (MON, time(20, 0)),
        (TUE, time(7, 0)),
    ]


def test_한_저장에_세_갈래가_함께_나온다():
    """편집 한 번이 고치고·지우고·세우는 일을 겸한다 — 갈래가 서로를 가리지 않아야 한다."""
    before = [_switch(time(7, 0), 23), _switch(time(16, 0), 24), _switch(time(20, 0), None)]
    after = [_switch(time(7, 0), 25), _switch(time(20, 0), None), _switch_on(TUE, time(9, 0), 26)]

    diffs = zone_schedule_change_service.switch_diffs(before, after)

    assert _rows(diffs) == [
        (MON, time(7, 0), ScheduleChangeKind.UPDATED, 23, 25),
        (MON, time(16, 0), ScheduleChangeKind.DELETED, 24, None),
        (TUE, time(9, 0), ScheduleChangeKind.CREATED, None, 26),
    ]
