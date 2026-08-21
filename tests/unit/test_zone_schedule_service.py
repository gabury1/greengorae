"""domain/services/zone — 전환점 목록 판정 넷의 경계 테스트.

한 인스턴스로는 못 답하는 것만 여기 있다 — 값 규칙(18~30 · 요일 · 끄기)은
`tests/unit/test_zone_schedule_entity.py` 가 진다. 여기서 못박는 것은 넷이다.

1. **경계가 둘로 갈렸는가** — `resolve_setpoint`·`run_of` 는 같은 시각을 포함하고
   `next_switch` 는 포함하지 않는다. 한쪽으로 몰면 전환점 위에 정확히 선 시각이 둘 다에 잡히거나 둘 다에서
   빠진다. 5분 틱이 정각에 도는 물건이라 그 시각이 늘 경계에 선다.
2. **앞선 전환점이 없으면 끄기인가** — *"각 요일은 00:00 에 꺼진 상태로 시작한다"* 는 규칙이
   판정으로 실재하는지. 이 규칙이 없으면 전날 마지막 값이 새벽까지 이어진다.
3. **요일이 서로 안 샌다** — 목록은 한 존의 이레치가 섞여 온다.
4. **겹침을 저장 전에 잡는가** — PK 가 막긴 하지만 그쪽은 통짜 교체 INSERT 중간에 터져
   무번역 500 이 된다.

시각·저장소를 안 받는 형태 자체도 여기서 지켜진다 — 이 파일은 DB 도 `now` 도 안 쓴다.
"""

from datetime import time
from uuid import uuid4

import pytest

from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.services.zone.zone_schedule_service import (
    next_switch,
    resolve_setpoint,
    run_of,
    validate_no_conflict,
)


ZONE_ID = uuid4()
MONDAY = 1
TUESDAY = 2


def _switch(at: time, setpoint_c: int | None, *, iso_weekday: int = MONDAY) -> ZoneSchedule:
    return ZoneSchedule(zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c)


def _weekday_schedule() -> list[ZoneSchedule]:
    """본죽 평일 한 벌 — 이관이 실제로 만드는 네 전환점이고 순서가 섞여 있다."""
    return [
        _switch(time(20, 0), None),
        _switch(time(7, 0), 23),
        _switch(time(16, 0), 23),
        _switch(time(14, 30), None),
    ]


class TestResolveSetpoint:
    def test_앞선_전환점이_없으면_꺼짐이다(self):
        # 각 요일은 00:00 에 꺼진 상태로 시작한다 — 전날 마지막 값이 새벽으로 안 넘어온다.
        assert resolve_setpoint(_weekday_schedule(), MONDAY, time(6, 59)) is None

    def test_전환점과_같은_시각은_그_값이다(self):
        # 경계 포함 — 5분 틱이 07:00 정각에 도는 물건이라 여기서 한 칸 밀리면 냉방이 늦는다.
        assert resolve_setpoint(_weekday_schedule(), MONDAY, time(7, 0)) == 23

    def test_전환점_사이는_앞선_값이_이어진다(self):
        assert resolve_setpoint(_weekday_schedule(), MONDAY, time(12, 0)) == 23

    def test_끄기_전환점_뒤는_꺼짐이다(self):
        assert resolve_setpoint(_weekday_schedule(), MONDAY, time(15, 0)) is None

    def test_마지막_전환점_뒤도_그_값이_이어진다(self):
        # 자정까지 이어진다 — 마지막이 끄기라 밤새 꺼진 상태다.
        assert resolve_setpoint(_weekday_schedule(), MONDAY, time(23, 59)) is None

    def test_마지막이_켜기면_자정까지_켜져_있다(self):
        schedules = [_switch(time(10, 0), 23), _switch(time(18, 0), 26)]
        assert resolve_setpoint(schedules, MONDAY, time(23, 59)) == 26

    def test_다른_요일의_전환점은_안_본다(self):
        schedules = [_switch(time(7, 0), 23, iso_weekday=TUESDAY)]
        assert resolve_setpoint(schedules, MONDAY, time(12, 0)) is None

    def test_전환점이_하나도_없으면_꺼짐이다(self):
        assert resolve_setpoint([], MONDAY, time(12, 0)) is None


class TestNextSwitch:
    def test_첫_전환점_전에는_그_첫_전환점이다(self):
        assert next_switch(_weekday_schedule(), MONDAY, time(0, 0)).at == time(7, 0)

    def test_같은_시각은_안_집고_그_다음을_집는다(self):
        # `resolve_setpoint` 와 경계가 갈린 자리 — 07:00 은 이미 "지금" 이다.
        assert next_switch(_weekday_schedule(), MONDAY, time(7, 0)).at == time(14, 30)

    def test_사이_시각에서는_뒤에_오는_첫_것이다(self):
        assert next_switch(_weekday_schedule(), MONDAY, time(12, 0)).at == time(14, 30)

    def test_마지막_전환점_뒤에는_없다(self):
        # 자정을 넘겨 다음 요일로 찾아가지 않는다.
        assert next_switch(_weekday_schedule(), MONDAY, time(20, 1)) is None

    def test_마지막_전환점과_같은_시각에도_없다(self):
        assert next_switch(_weekday_schedule(), MONDAY, time(20, 0)) is None

    def test_전환점_자체를_낸다(self):
        # 시각만 내면 "다음이 몇 도인가" 를 호출부가 다시 뒤져야 한다.
        assert next_switch(_weekday_schedule(), MONDAY, time(15, 0)).setpoint_c == 23

    def test_다른_요일의_전환점은_안_본다(self):
        schedules = [_switch(time(10, 0), 23, iso_weekday=TUESDAY)]
        assert next_switch(schedules, MONDAY, time(0, 0)) is None

    def test_전환점이_하나도_없으면_없다(self):
        assert next_switch([], MONDAY, time(0, 0)) is None


class TestRunOf:
    """`resolve_setpoint` 와 같은 술어인데 **좌표를 낸다** — 그 run 을 고칠 자리가 쓴다."""

    def test_사이_시각에서는_앞선_마지막_전환점이다(self):
        run = run_of(_weekday_schedule(), MONDAY, time(12, 0))
        assert (run.at, run.setpoint_c) == (time(7, 0), 23)

    def test_전환점_위에_정확히_선_시각은_그_전환점이다(self):
        # `next_switch` 와 경계가 갈린 자리 — 07:00 은 "지금" 이라 여기 잡힌다.
        assert run_of(_weekday_schedule(), MONDAY, time(7, 0)).at == time(7, 0)

    def test_첫_전환점_앞에는_없다(self):
        # "각 요일은 00:00 에 꺼진 상태로 시작한다" 는 규칙이 여기서도 같은 답을 낸다.
        assert run_of(_weekday_schedule(), MONDAY, time(6, 59)) is None

    def test_끄기_구간도_전환점을_낸다(self):
        # `None`(앞선 것이 없다)과 "찾았는데 끄기" 를 합치지 않는다 — 서로 다른 사실이다.
        run = run_of(_weekday_schedule(), MONDAY, time(15, 0))
        assert (run.at, run.setpoint_c) == (time(14, 30), None)

    def test_값이_아니라_좌표를_낸다(self):
        # 값만으로는 그것이 어느 좌표의 것인지 못 짚어, 미는 쪽이 답을 못 쓴다.
        run = run_of(_weekday_schedule(), MONDAY, time(12, 0))
        assert (run.zone_id, run.iso_weekday) == (ZONE_ID, MONDAY)

    def test_다른_요일의_전환점은_안_본다(self):
        schedules = [_switch(time(6, 0), 23, iso_weekday=TUESDAY)]
        assert run_of(schedules, MONDAY, time(12, 0)) is None

    def test_전환점이_하나도_없으면_없다(self):
        assert run_of([], MONDAY, time(12, 0)) is None


class TestValidateNoConflict:
    def test_겹치지_않으면_통과한다(self):
        assert validate_no_conflict(_weekday_schedule()) is None

    def test_빈_목록도_통과한다(self):
        # 빈 시간표는 겹침이 아니다 — "설정을 안 했다" 는 창구가 따로 가른다.
        assert validate_no_conflict([]) is None

    def test_같은_요일_같은_시각이_둘이면_거절한다(self):
        schedules = [_switch(time(7, 0), 23), _switch(time(7, 0), 26)]
        with pytest.raises(ValueError):
            validate_no_conflict(schedules)

    def test_값이_같아도_좌표가_겹치면_거절한다(self):
        # PK 가 좌표만 보므로 값이 같아도 두 행은 못 앉는다.
        schedules = [_switch(time(7, 0), 23), _switch(time(7, 0), 23)]
        with pytest.raises(ValueError):
            validate_no_conflict(schedules)

    def test_요일이_다르면_같은_시각도_통과한다(self):
        schedules = [_switch(time(7, 0), 23), _switch(time(7, 0), 23, iso_weekday=TUESDAY)]
        assert validate_no_conflict(schedules) is None

    def test_겹친_좌표를_메시지에_적는다(self):
        # 통짜 교체라 어느 줄이 문제인지 못 짚으면 편집 화면이 안내할 것이 없다.
        schedules = [_switch(time(14, 30), 23), _switch(time(14, 30), None)]
        with pytest.raises(ValueError, match="14:30"):
            validate_no_conflict(schedules)
