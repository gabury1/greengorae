"""피드백 가드들의 경계 테스트.

여기서 못박는 것은 넷이다.

1. **쿨다운 경계가 통과 쪽인가** — *"10분 뒤에 다시"* 라고 안내해 놓고 그 10분째에 또 거절하면
   안내가 거짓말이 된다.
2. **확장이 지금 구간을 안 집는가 · 꺼진 구간에서 아무것도 안 집는가** — 지금 구간은 이미 민
   자리이고, 꺼진 구간까지 집으면 *"안 켜는 시간대를 한꺼번에 켜자"* 가 된다.
3. **확장이 요일을 안 넘어 좁혀지지 않는가** — 본죽 평일이 월~금 같은 값을 드는 모양이라,
   요일로 좁히면 확장이 번져야 할 자리의 대부분을 못 찾는다.
4. **기준값을 목록에서 읽지 않고 인자로 받는가** — 확장은 피드백이 이미 조정한 **뒤**에
   오므로, 목록에서 그 구간의 값을 읽으면 조정 후 값이 나와 형제 구간이 하나도 안 잡힌다.

NOTE **"누른 시각이 어느 구간인가" 를 재는 테스트가 여기 없는 것이 정상이다**(2026-08-24).
`expandable_runs` 가 시각 대신 **조정된 전환점의 좌표**(`origin`)와 **조정 전 값**
(`setpoint_c`)을 받게 되면서 그 판정이 이 함수에서 사라졌다 — 앞선 전환점을 찾는 일은
이제 부르는 쪽(피드백 창구)이 하고, 그 자리의 테스트는 창구 테스트에 있다.

NOTE **일일 상한을 재는 테스트가 여기 없는 것이 정상이다** — 그 가드를 만들지 않기로 했다.
근거는 `feedback_guard_service` 모듈 docstring 에 있다.

NOTE **하드리밋(18~30 경계) 을 재는 테스트도 여기 없다.** 예전엔 `ensure_within_hard_limit`
가 그 범위를 손으로 다시 비교했는데, 규칙 소유자는 이미 `ZoneSchedule` 하나라 그 검사가
중복이었다(은수 지적, 2026-08-24). 경계 테스트는 `test_zone_schedule_entity.py` 에 있다 —
`setpoint_c` 가 18/30 을 포함하고 그 밖을 거절하는지가 거기서 이미 재진다.

가드가 시각을 안 만지는 형태 자체도 여기서 지켜진다 — 이 파일은 `now` 를 직접 만들어 넘긴다.
시간표는 인자가 아니라 **대역 저장소**가 낸다(`_guard`) — `expandable_runs` 가 좌표로 스스로
읽는 것이 지금의 전제이고, DB 는 여전히 안 쓴다. 쿨다운은 그 갈래가 아니다: 재료가 이력 표라
그쪽은 시각을 그대로 받는다.
"""

from datetime import datetime, time, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.services.zone.feedback_guard_service import (
    DEFAULT_FEEDBACK_COOLDOWN_SECONDS,
    FeedbackGuardService,
)


NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)
STORE_ID = uuid4()
ZONE_ID = uuid4()
MONDAY = 1
TUESDAY = 2
SATURDAY = 6


class FakeZoneScheduleRepository:
    """시간표 포트 대역 — 심어 둔 목록을 그대로 낸다.

    읽기 슬롯 하나만 든다. 가드는 아무것도 저장하지 않으므로 C/U/D 를 흉내내면 이 파일이
    재는 것과 무관한 세상이 늘어난다.

    `reads` 는 어느 좌표로 읽었는지를 적는다 — 창구가 넘긴 매장 경계가 포트까지 그대로
    가는지, 끄기가 저장소를 아예 안 건드리는지를 재는 재료다.
    """

    def __init__(self, schedules: list[ZoneSchedule] | None = None):
        self.schedules = list(schedules or [])
        self.reads: list[tuple[UUID, UUID]] = []

    def find_all(self, *, store_id: UUID, zone_id: UUID) -> list[ZoneSchedule]:
        self.reads.append((store_id, zone_id))
        return sorted(self.schedules, key=lambda schedule: (schedule.iso_weekday, schedule.at))


def _guard(schedules: list[ZoneSchedule] | None = None) -> FeedbackGuardService:
    return FeedbackGuardService(FakeZoneScheduleRepository(schedules))


def _ensure_cooldown_passed(*args) -> None:
    """쿨다운은 저장소를 안 쓴다 — 대역을 빈 채로 물려도 재는 것이 안 바뀐다."""
    return _guard().ensure_cooldown_passed(*args)


def _expandable_runs(
    schedules: list[ZoneSchedule],
    *,
    setpoint_c: int | None,
    origin: tuple[int, time],
) -> list[ZoneSchedule]:
    """좌표는 이 파일 어디서나 같아서 여기 한 번만 적는다 — 재는 것은 값과 `origin` 뿐이다."""
    return _guard(schedules).expandable_runs(
        store_id=STORE_ID, zone_id=ZONE_ID, setpoint_c=setpoint_c, origin=origin
    )


def _switch(at: time, setpoint_c: int | None, *, iso_weekday: int = MONDAY) -> ZoneSchedule:
    return ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c)


def _weekday_schedule(iso_weekday: int = MONDAY) -> list[ZoneSchedule]:
    """본죽 평일 한 벌 — 이관이 실제로 만드는 네 전환점이고 순서가 섞여 있다."""
    return [
        _switch(time(20, 0), None, iso_weekday=iso_weekday),
        _switch(time(7, 0), 23, iso_weekday=iso_weekday),
        _switch(time(16, 0), 23, iso_weekday=iso_weekday),
        _switch(time(14, 30), None, iso_weekday=iso_weekday),
    ]


class TestEnsureCooldownPassed:
    def test_민_적이_없으면_통과한다(self):
        assert _ensure_cooldown_passed(None, NOW) is None

    def test_충분히_지났으면_통과한다(self):
        last = NOW - timedelta(seconds=DEFAULT_FEEDBACK_COOLDOWN_SECONDS + 1)
        assert _ensure_cooldown_passed(last, NOW) is None

    def test_정확히_쿨다운만큼_지난_순간은_통과한다(self):
        # 막는 쪽으로 한 칸 밀면 안내한 그 시각에 또 거절하게 된다.
        last = NOW - timedelta(seconds=DEFAULT_FEEDBACK_COOLDOWN_SECONDS)
        assert _ensure_cooldown_passed(last, NOW) is None

    def test_덜_지났으면_거절한다(self):
        last = NOW - timedelta(seconds=DEFAULT_FEEDBACK_COOLDOWN_SECONDS - 1)
        with pytest.raises(ValueError):
            _ensure_cooldown_passed(last, NOW)

    def test_초_단위_연타를_거절한다(self):
        with pytest.raises(ValueError):
            _ensure_cooldown_passed(NOW - timedelta(seconds=2), NOW)

    def test_남은_초를_메시지에_적는다(self):
        # 채널이 그대로 안내한다 — 얼마나 기다리라는 말이 없으면 사장님은 계속 누른다.
        last = NOW - timedelta(seconds=DEFAULT_FEEDBACK_COOLDOWN_SECONDS - 30)
        with pytest.raises(ValueError, match="30초"):
            _ensure_cooldown_passed(last, NOW)

    def test_창구가_다른_기다림을_쥐면_그것을_쓴다(self):
        assert _ensure_cooldown_passed(NOW - timedelta(seconds=61), NOW, 60) is None
        with pytest.raises(ValueError):
            _ensure_cooldown_passed(NOW - timedelta(seconds=59), NOW, 60)

    def test_기본값은_십분이다(self):
        assert DEFAULT_FEEDBACK_COOLDOWN_SECONDS == 600


class TestExpandableRuns:
    """`expandable_runs(*, store_id, zone_id, setpoint_c, origin)` — 확장이 물을 대상."""

    def test_같은_값인_다른_구간을_집는다(self):
        # 월 07:00 전환점(23)을 밀었다. 같은 23 을 든 16:00 이 확장 대상이다.
        runs = _expandable_runs(_weekday_schedule(), setpoint_c=23, origin=(MONDAY, time(7, 0)))
        assert [(run.iso_weekday, run.at) for run in runs] == [(MONDAY, time(16, 0))]

    def test_민_전환점_자체는_안_집는다(self):
        # 그 좌표는 피드백이 이미 조정한 자리라 다시 물을 대상이 아니다.
        runs = _expandable_runs(_weekday_schedule(), setpoint_c=23, origin=(MONDAY, time(7, 0)))
        assert all((run.iso_weekday, run.at) != (MONDAY, time(7, 0)) for run in runs)

    def test_기준값은_조정_전_값이다(self):
        """목록에서 읽으면 조정 **후** 값이 나와 형제 구간이 하나도 안 잡힌다.

        확장은 피드백이 이미 시간표를 고친 뒤에 온다 — 아래 목록의 07:00 은 24 로 밀린
        상태이고 형제 16:00 은 아직 23 이다. 기준을 이력 행의 `before_c`(23)로 넘겨야
        그 형제가 잡힌다.
        """
        adjusted = [_switch(time(7, 0), 24), _switch(time(16, 0), 23)]

        picked_by_old_value = _expandable_runs(adjusted, setpoint_c=23, origin=(MONDAY, time(7, 0)))
        picked_by_new_value = _expandable_runs(adjusted, setpoint_c=24, origin=(MONDAY, time(7, 0)))

        assert [run.at for run in picked_by_old_value] == [time(16, 0)]
        assert picked_by_new_value == []

    def test_다른_값인_구간은_안_집는다(self):
        schedules = [_switch(time(7, 0), 23), _switch(time(16, 0), 26)]
        assert _expandable_runs(schedules, setpoint_c=23, origin=(MONDAY, time(7, 0))) == []

    def test_요일을_넘어_같은_값을_집는다(self):
        # 본죽 평일은 월~금이 같은 값을 든다 — 요일로 좁히면 번져야 할 자리를 대부분 못 찾는다.
        schedules = _weekday_schedule(MONDAY) + _weekday_schedule(TUESDAY)
        runs = _expandable_runs(schedules, setpoint_c=23, origin=(MONDAY, time(7, 0)))
        assert [(run.iso_weekday, run.at) for run in runs] == [
            (MONDAY, time(16, 0)),
            (TUESDAY, time(7, 0)),
            (TUESDAY, time(16, 0)),
        ]

    def test_저장소가_낸_것_밖은_안_본다(self):
        # 그 존에 월요일치만 저장돼 있으면 결과도 월요일치뿐이다 — 없는 요일을 지어내지 않는다.
        runs = _expandable_runs(_weekday_schedule(MONDAY), setpoint_c=23, origin=(MONDAY, time(7, 0)))
        assert all(run.iso_weekday == MONDAY for run in runs)

    def test_끄기는_아무것도_안_집는다(self):
        # 20:00·14:30 이 둘 다 꺼짐이다. 같은 None 을 든 형제를 집으면 "안 켜는 시간대를
        # 한꺼번에 켜자" 가 되어 사장님이 승인한 적 없는 일이 된다.
        assert _expandable_runs(_weekday_schedule(), setpoint_c=None, origin=(MONDAY, time(14, 30))) == []

    def test_전환점이_하나도_없으면_빈_목록이다(self):
        assert _expandable_runs([], setpoint_c=23, origin=(MONDAY, time(7, 0))) == []

    def test_요일_시각_순으로_낸다(self):
        # 이 목록이 그대로 승인 화면에 뜬다 — 부를 때마다 순서가 흔들리면 물음이 매번 달라 보인다.
        schedules = [
            _switch(time(16, 0), 23, iso_weekday=SATURDAY),
            _switch(time(10, 0), 23, iso_weekday=SATURDAY),
            _switch(time(7, 0), 23),
            _switch(time(16, 0), 23),
        ]
        runs = _expandable_runs(schedules, setpoint_c=23, origin=(MONDAY, time(7, 0)))
        assert [(run.iso_weekday, run.at) for run in runs] == [
            (MONDAY, time(16, 0)),
            (SATURDAY, time(10, 0)),
            (SATURDAY, time(16, 0)),
        ]


class TestReadsItself:
    """목록을 인자로 받지 않고 **좌표로 스스로 읽는가** — 이 판이 바꾼 전제다."""

    def test_넘긴_경계가_포트까지_그대로_간다(self):
        # 매장 경계가 중간에서 사라지면 남의 매장 존의 시간표로 확장 대상이 정해진다.
        repository = FakeZoneScheduleRepository(_weekday_schedule())

        FeedbackGuardService(repository).expandable_runs(
            store_id=STORE_ID, zone_id=ZONE_ID, setpoint_c=23, origin=(MONDAY, time(7, 0))
        )

        assert repository.reads == [(STORE_ID, ZONE_ID)]

    def test_끄기면_저장소를_아예_안_읽는다(self):
        # 답이 이미 빈 목록이라 읽을 이유가 없다.
        repository = FakeZoneScheduleRepository(_weekday_schedule())

        runs = FeedbackGuardService(repository).expandable_runs(
            store_id=STORE_ID, zone_id=ZONE_ID, setpoint_c=None, origin=(MONDAY, time(14, 30))
        )

        assert (runs, repository.reads) == ([], [])
