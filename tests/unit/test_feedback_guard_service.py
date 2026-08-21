"""피드백 가드 셋의 경계 테스트.

여기서 못박는 것은 넷이다.

1. **하드리밋이 양끝을 포함하는가** — 18℃ 와 30℃ 는 고를 수 있는 값이다. 한 칸 안으로 조이면
   사장님이 화면에 보이는 값을 못 고른다.
2. **쿨다운 경계가 통과 쪽인가** — *"10분 뒤에 다시"* 라고 안내해 놓고 그 10분째에 또 거절하면
   안내가 거짓말이 된다.
3. **확장이 지금 구간을 안 집는가 · 꺼진 구간에서 아무것도 안 집는가** — 지금 구간은 이미 민
   자리이고, 꺼진 구간까지 집으면 *"안 켜는 시간대를 한꺼번에 켜자"* 가 된다.
4. **확장이 요일을 안 넘어 좁혀지지 않는가** — 본죽 평일이 월~금 같은 값을 드는 모양이라,
   요일로 좁히면 확장이 번져야 할 자리의 대부분을 못 찾는다.

NOTE **일일 상한을 재는 테스트가 여기 없는 것이 정상이다** — 그 가드를 만들지 않기로 했다.
근거는 `feedback_guard_service` 모듈 docstring 에 있다.

가드가 시각·저장소를 안 만지는 형태 자체도 여기서 지켜진다 — 이 파일은 DB 를 안 쓰고 `now` 를
직접 만들어 넘긴다.
"""

from datetime import datetime, time, timedelta, timezone
from uuid import uuid4

import pytest

from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.services.zone.feedback_guard_service import (
    DEFAULT_FEEDBACK_COOLDOWN_SECONDS,
    ensure_cooldown_passed,
    ensure_within_hard_limit,
    expandable_runs,
)


NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)
ZONE_ID = uuid4()
MONDAY = 1
TUESDAY = 2
SATURDAY = 6


def _switch(at: time, setpoint_c: int | None, *, iso_weekday: int = MONDAY) -> ZoneSchedule:
    return ZoneSchedule(zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c)


def _weekday_schedule(iso_weekday: int = MONDAY) -> list[ZoneSchedule]:
    """본죽 평일 한 벌 — 이관이 실제로 만드는 네 전환점이고 순서가 섞여 있다."""
    return [
        _switch(time(20, 0), None, iso_weekday=iso_weekday),
        _switch(time(7, 0), 23, iso_weekday=iso_weekday),
        _switch(time(16, 0), 23, iso_weekday=iso_weekday),
        _switch(time(14, 30), None, iso_weekday=iso_weekday),
    ]


class TestEnsureWithinHardLimit:
    def test_범위_안이면_통과한다(self):
        assert ensure_within_hard_limit(23) is None

    def test_아래_끝은_고를_수_있다(self):
        assert ensure_within_hard_limit(18) is None

    def test_위_끝은_고를_수_있다(self):
        assert ensure_within_hard_limit(30) is None

    def test_한_칸_아래는_거절한다(self):
        # 계속 누르면 여기로 흘러간다 — ±1℃ 를 미는 쪽이 앉히기 전에 재야 한다.
        with pytest.raises(ValueError):
            ensure_within_hard_limit(17)

    def test_한_칸_위는_거절한다(self):
        with pytest.raises(ValueError):
            ensure_within_hard_limit(31)

    def test_허용_범위를_메시지에_적는다(self):
        # 채널이 *"이미 가장 낮습니다"* 를 말하려면 어느 규칙에 걸렸는지가 어휘로 남아야 한다.
        with pytest.raises(ValueError, match="18"):
            ensure_within_hard_limit(17)


class TestEnsureCooldownPassed:
    def test_민_적이_없으면_통과한다(self):
        assert ensure_cooldown_passed(None, NOW) is None

    def test_충분히_지났으면_통과한다(self):
        last = NOW - timedelta(seconds=DEFAULT_FEEDBACK_COOLDOWN_SECONDS + 1)
        assert ensure_cooldown_passed(last, NOW) is None

    def test_정확히_쿨다운만큼_지난_순간은_통과한다(self):
        # 막는 쪽으로 한 칸 밀면 안내한 그 시각에 또 거절하게 된다.
        last = NOW - timedelta(seconds=DEFAULT_FEEDBACK_COOLDOWN_SECONDS)
        assert ensure_cooldown_passed(last, NOW) is None

    def test_덜_지났으면_거절한다(self):
        last = NOW - timedelta(seconds=DEFAULT_FEEDBACK_COOLDOWN_SECONDS - 1)
        with pytest.raises(ValueError):
            ensure_cooldown_passed(last, NOW)

    def test_초_단위_연타를_거절한다(self):
        with pytest.raises(ValueError):
            ensure_cooldown_passed(NOW - timedelta(seconds=2), NOW)

    def test_남은_초를_메시지에_적는다(self):
        # 채널이 그대로 안내한다 — 얼마나 기다리라는 말이 없으면 사장님은 계속 누른다.
        last = NOW - timedelta(seconds=DEFAULT_FEEDBACK_COOLDOWN_SECONDS - 30)
        with pytest.raises(ValueError, match="30초"):
            ensure_cooldown_passed(last, NOW)

    def test_창구가_다른_기다림을_쥐면_그것을_쓴다(self):
        assert ensure_cooldown_passed(NOW - timedelta(seconds=61), NOW, 60) is None
        with pytest.raises(ValueError):
            ensure_cooldown_passed(NOW - timedelta(seconds=59), NOW, 60)

    def test_기본값은_십분이다(self):
        assert DEFAULT_FEEDBACK_COOLDOWN_SECONDS == 600


class TestExpandableRuns:
    def test_같은_값인_다른_구간을_집는다(self):
        # 월 12:00 은 07:00→23 구간이다. 같은 23 을 든 16:00 이 확장 대상이다.
        runs = expandable_runs(_weekday_schedule(), MONDAY, time(12, 0))
        assert [(run.iso_weekday, run.at) for run in runs] == [(MONDAY, time(16, 0))]

    def test_지금_구간_자체는_안_집는다(self):
        runs = expandable_runs(_weekday_schedule(), MONDAY, time(12, 0))
        assert all(run.at != time(7, 0) for run in runs)

    def test_전환점과_같은_시각도_지금_구간이다(self):
        # 경계 포함 — 07:00 정각에 누른 것은 07:00 구간을 민 것이다.
        runs = expandable_runs(_weekday_schedule(), MONDAY, time(7, 0))
        assert [run.at for run in runs] == [time(16, 0)]

    def test_다른_값인_구간은_안_집는다(self):
        schedules = [_switch(time(7, 0), 23), _switch(time(16, 0), 26)]
        assert expandable_runs(schedules, MONDAY, time(12, 0)) == []

    def test_요일을_넘어_같은_값을_집는다(self):
        # 본죽 평일은 월~금이 같은 값을 든다 — 요일로 좁히면 번져야 할 자리를 대부분 못 찾는다.
        schedules = _weekday_schedule(MONDAY) + _weekday_schedule(TUESDAY)
        runs = expandable_runs(schedules, MONDAY, time(12, 0))
        assert [(run.iso_weekday, run.at) for run in runs] == [
            (MONDAY, time(16, 0)),
            (TUESDAY, time(7, 0)),
            (TUESDAY, time(16, 0)),
        ]

    def test_넘긴_목록_밖은_안_본다(self):
        # 범위를 여기서 안 박으므로 하루치만 물으려는 창구는 하루치를 넘기면 된다.
        runs = expandable_runs(_weekday_schedule(MONDAY), MONDAY, time(12, 0))
        assert all(run.iso_weekday == MONDAY for run in runs)

    def test_꺼진_구간에서는_아무것도_안_집는다(self):
        # 14:30 뒤는 꺼짐이다. 같은 None 을 든 20:00 을 집으면 안 켜는 시간대를 켜자는 말이 된다.
        assert expandable_runs(_weekday_schedule(), MONDAY, time(15, 0)) == []

    def test_앞선_전환점이_없으면_아무것도_안_집는다(self):
        # 각 요일은 00:00 에 꺼진 상태로 시작한다 — 밀 구간 자체가 없다.
        assert expandable_runs(_weekday_schedule(), MONDAY, time(6, 59)) == []

    def test_전환점이_하나도_없으면_빈_목록이다(self):
        assert expandable_runs([], MONDAY, time(12, 0)) == []

    def test_요일_시각_순으로_낸다(self):
        # 이 목록이 그대로 승인 화면에 뜬다 — 부를 때마다 순서가 흔들리면 물음이 매번 달라 보인다.
        schedules = [
            _switch(time(16, 0), 23, iso_weekday=SATURDAY),
            _switch(time(10, 0), 23, iso_weekday=SATURDAY),
            _switch(time(7, 0), 23),
            _switch(time(16, 0), 23),
        ]
        runs = expandable_runs(schedules, MONDAY, time(12, 0))
        assert [(run.iso_weekday, run.at) for run in runs] == [
            (MONDAY, time(16, 0)),
            (SATURDAY, time(10, 0)),
            (SATURDAY, time(16, 0)),
        ]
