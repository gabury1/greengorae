"""domain/services/zone — 전환점 판정 셋의 경계 테스트.

한 인스턴스로는 못 답하는 것만 여기 있다 — 값 규칙(18~30 · 요일 · 끄기)은
`tests/unit/test_zone_schedule_entity.py` 가 진다. 여기서 못박는 것은 다섯이다.

1. **경계가 둘로 갈렸는가** — `resolve_setpoint`·`run_of` 는 같은 시각을 포함하고
   `next_switch` 는 포함하지 않는다. 한쪽으로 몰면 전환점 위에 정확히 선 시각이 둘 다에 잡히거나 둘 다에서
   빠진다. 5분 틱이 정각에 도는 물건이라 그 시각이 늘 경계에 선다.
2. **앞선 전환점이 없으면 끄기인가** — *"각 요일은 00:00 에 꺼진 상태로 시작한다"* 는 규칙이
   판정으로 실재하는지. 이 규칙이 없으면 전날 마지막 값이 새벽까지 이어진다.
3. **요일이 서로 안 샌다** — 목록은 한 존의 이레치가 섞여 온다.
4. **겹침을 저장 전에 잡는가** — PK 가 막긴 하지만 그쪽은 트랜잭션을 통째로 못 쓰게 만들어
   무번역 500 이 된다.
5. **"시간표가 없다" 와 "지금은 꺼짐" 이 갈리는가** — `resolve_setpoint` 만 지는 구별이다.
   5분 틱이 그 답으로 *"이 존에 쏠 것이 있나"* 를 정한다.

목록은 인자가 아니라 **대역 저장소**가 낸다(`_service`) — 판정이 좌표로 스스로 읽는 것이 지금의
전제이고, DB 는 여전히 안 쓴다.

NOTE **좌표 슬롯 셋은 여전히 시각을 안 받는다** — `_resolve_setpoint`·`_run_of`·`_next_switch`
를 거치는 테스트에 `now` 가 없다. 시각이 들어오는 것은 구간 슬롯(`switch_in_window`) 하나뿐이고,
그쪽은 창의 양 끝이 곧 인자라 요일·시각 한 벌로는 물음이 안 선다. 그 창은 **이미 KST 로 접힌
값**이라 이 파일도 KST 로 만들어 넘긴다 — 접는 것은 `now` 를 쥔 바깥의 일이다.

NOTE **좌표 충돌 판정은 여기에 없다.** 예전엔 `validate_no_conflict` 가 한 목록 안의
겹침을 미리 쟀는데, 저장이 편집 하나씩으로 바뀌면서(2026-08-24) 미리 잴 목록 자체가
사라졌다. 지금은 저장소가 **존 락 안에서** 그 좌표가 비었는지 보고 `ValueError` 를 낸다
(`ZoneScheduleRepository` 모듈 docstring).
"""

from datetime import datetime, time, timedelta
from uuid import UUID, uuid4

import pytest

from app.common.clock import KST
from app.core.domain.models.zone.schedule import ScheduledSetpoint, ZoneSchedule
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService


STORE_ID = uuid4()
ZONE_ID = uuid4()
MONDAY = 1
TUESDAY = 2


class FakeZoneScheduleRepository:
    """시간표 포트 대역 — 심어 둔 목록을 그대로 낸다.

    읽기 슬롯 하나만 든다. 판정은 아무것도 저장하지 않으므로 C/U/D 를 흉내내면 이 파일이
    재는 것과 무관한 세상이 늘어난다.

    `reads` 는 **어느 좌표로 몇 번 읽었는지**를 적는다 — `resolve_setpoint` 가 한 존의
    시간표를 한 번만 읽는지, 창구가 넘긴 경계가 포트까지 그대로 가는지를 재는 재료다.
    """

    def __init__(self, schedules: list[ZoneSchedule] | None = None):
        self.schedules = list(schedules or [])
        self.reads: list[tuple[UUID, UUID]] = []

    def find_all(self, *, store_id: UUID, zone_id: UUID) -> list[ZoneSchedule]:
        self.reads.append((store_id, zone_id))
        return sorted(self.schedules, key=lambda schedule: (schedule.iso_weekday, schedule.at))


def _service(schedules: list[ZoneSchedule]) -> ZoneScheduleService:
    return ZoneScheduleService(FakeZoneScheduleRepository(schedules))


def _resolve_setpoint(schedules: list[ZoneSchedule], iso_weekday: int, at: time) -> ScheduledSetpoint | None:
    """좌표는 이 파일 어디서나 같아서 여기 한 번만 적는다 — 재는 것은 요일·시각뿐이다."""
    return _service(schedules).resolve_setpoint(
        store_id=STORE_ID, zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at
    )


def _run_of(schedules: list[ZoneSchedule], iso_weekday: int, at: time) -> ZoneSchedule | None:
    return _service(schedules).run_of(store_id=STORE_ID, zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at)


def _next_switch(schedules: list[ZoneSchedule], iso_weekday: int, at: time) -> ZoneSchedule | None:
    return _service(schedules).next_switch(store_id=STORE_ID, zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at)


def _switch(at: time, setpoint_c: int | None, *, iso_weekday: int = MONDAY) -> ZoneSchedule:
    return ZoneSchedule(zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c)


def _switch_in_window(schedules: list[ZoneSchedule], start: datetime, end: datetime) -> ZoneSchedule | None:
    return _service(schedules).switch_in_window(store_id=STORE_ID, zone_id=ZONE_ID, start=start, end=end)


def _setpoints_in_window(
    schedules: list[ZoneSchedule], start: datetime, end: datetime
) -> list[tuple[datetime, int | None]]:
    return _service(schedules).setpoints_in_window(store_id=STORE_ID, zone_id=ZONE_ID, start=start, end=end)


def _kst(*, day: int, hour: int, minute: int = 0) -> datetime:
    """2026-08 의 어느 날 KST. 8/24 가 월요일이라 `day` 를 그 주에서 고른다."""
    return datetime(2026, 8, day, hour, minute, tzinfo=KST)


def _weekday_schedule() -> list[ZoneSchedule]:
    """본죽 평일 한 벌 — 이관이 실제로 만드는 네 전환점이고 순서가 섞여 있다."""
    return [
        _switch(time(20, 0), None),
        _switch(time(7, 0), 23),
        _switch(time(16, 0), 23),
        _switch(time(14, 30), None),
    ]


class TestResolveSetpoint:
    """지금을 지배하는 설정 — **끄기와 "시간표가 없다" 를 가르는** 슬롯이다.

    5분 틱이 매 틱 이 답을 다시 쏘기 때문에(`DispatchZoneScheduleUsecase`) 그 둘이 뭉치면
    자동으로 따를 규칙이 없는 존까지 5분마다 꺼진다.
    """

    def test_앞선_전환점이_없으면_꺼짐이다(self):
        # 각 요일은 00:00 에 꺼진 상태로 시작한다 — 전날 마지막 값이 새벽으로 안 넘어온다.
        assert _resolve_setpoint(_weekday_schedule(), MONDAY, time(6, 59)).setpoint_c is None

    def test_전환점과_같은_시각은_그_값이다(self):
        # 경계 포함 — 5분 틱이 07:00 정각에 도는 물건이라 여기서 한 칸 밀리면 냉방이 늦는다.
        assert _resolve_setpoint(_weekday_schedule(), MONDAY, time(7, 0)).setpoint_c == 23

    def test_전환점_사이는_앞선_값이_이어진다(self):
        assert _resolve_setpoint(_weekday_schedule(), MONDAY, time(12, 0)).setpoint_c == 23

    def test_끄기_전환점_뒤는_꺼짐이다(self):
        assert _resolve_setpoint(_weekday_schedule(), MONDAY, time(15, 0)).setpoint_c is None

    def test_마지막_전환점_뒤도_그_값이_이어진다(self):
        # 자정까지 이어진다 — 마지막이 끄기라 밤새 꺼진 상태다.
        assert _resolve_setpoint(_weekday_schedule(), MONDAY, time(23, 59)).setpoint_c is None

    def test_마지막이_켜기면_자정까지_켜져_있다(self):
        schedules = [_switch(time(10, 0), 23), _switch(time(18, 0), 26)]
        assert _resolve_setpoint(schedules, MONDAY, time(23, 59)).setpoint_c == 26

    def test_다른_요일의_전환점은_안_본다(self):
        # 그 요일에 앞선 것이 없으니 꺼짐이다 — 시간표 자체는 있으므로 답은 나온다.
        schedules = [_switch(time(7, 0), 23, iso_weekday=TUESDAY)]
        assert _resolve_setpoint(schedules, MONDAY, time(12, 0)).setpoint_c is None

    def test_전환점이_하나도_없으면_답이_없다(self):
        # "꺼짐" 이 아니라 **낼 답이 없다** — 자동으로 따를 규칙이 없는 존이다.
        assert _resolve_setpoint([], MONDAY, time(12, 0)) is None


class TestNextSwitch:
    def test_첫_전환점_전에는_그_첫_전환점이다(self):
        assert _next_switch(_weekday_schedule(), MONDAY, time(0, 0)).at == time(7, 0)

    def test_같은_시각은_안_집고_그_다음을_집는다(self):
        # `resolve_setpoint` 와 경계가 갈린 자리 — 07:00 은 이미 "지금" 이다.
        assert _next_switch(_weekday_schedule(), MONDAY, time(7, 0)).at == time(14, 30)

    def test_사이_시각에서는_뒤에_오는_첫_것이다(self):
        assert _next_switch(_weekday_schedule(), MONDAY, time(12, 0)).at == time(14, 30)

    def test_마지막_전환점_뒤에는_없다(self):
        # 자정을 넘겨 다음 요일로 찾아가지 않는다.
        assert _next_switch(_weekday_schedule(), MONDAY, time(20, 1)) is None

    def test_마지막_전환점과_같은_시각에도_없다(self):
        assert _next_switch(_weekday_schedule(), MONDAY, time(20, 0)) is None

    def test_전환점_자체를_낸다(self):
        # 시각만 내면 "다음이 몇 도인가" 를 호출부가 다시 뒤져야 한다.
        assert _next_switch(_weekday_schedule(), MONDAY, time(15, 0)).setpoint_c == 23

    def test_다른_요일의_전환점은_안_본다(self):
        schedules = [_switch(time(10, 0), 23, iso_weekday=TUESDAY)]
        assert _next_switch(schedules, MONDAY, time(0, 0)) is None

    def test_전환점이_하나도_없으면_없다(self):
        assert _next_switch([], MONDAY, time(0, 0)) is None


class TestRunOf:
    """`resolve_setpoint` 와 같은 판정인데 **좌표를 낸다** — 그 run 을 고칠 자리가 쓴다."""

    def test_사이_시각에서는_앞선_마지막_전환점이다(self):
        run = _run_of(_weekday_schedule(), MONDAY, time(12, 0))
        assert (run.at, run.setpoint_c) == (time(7, 0), 23)

    def test_전환점_위에_정확히_선_시각은_그_전환점이다(self):
        # `next_switch` 와 경계가 갈린 자리 — 07:00 은 "지금" 이라 여기 잡힌다.
        assert _run_of(_weekday_schedule(), MONDAY, time(7, 0)).at == time(7, 0)

    def test_첫_전환점_앞에는_없다(self):
        # "각 요일은 00:00 에 꺼진 상태로 시작한다" 는 규칙이 여기서도 같은 답을 낸다.
        assert _run_of(_weekday_schedule(), MONDAY, time(6, 59)) is None

    def test_끄기_구간도_전환점을_낸다(self):
        # `None`(앞선 것이 없다)과 "찾았는데 끄기" 를 합치지 않는다 — 서로 다른 사실이다.
        run = _run_of(_weekday_schedule(), MONDAY, time(15, 0))
        assert (run.at, run.setpoint_c) == (time(14, 30), None)

    def test_값이_아니라_좌표를_낸다(self):
        # 값만으로는 그것이 어느 좌표의 것인지 못 짚어, 미는 쪽이 답을 못 쓴다.
        run = _run_of(_weekday_schedule(), MONDAY, time(12, 0))
        assert (run.zone_id, run.iso_weekday) == (ZONE_ID, MONDAY)

    def test_다른_요일의_전환점은_안_본다(self):
        schedules = [_switch(time(6, 0), 23, iso_weekday=TUESDAY)]
        assert _run_of(schedules, MONDAY, time(12, 0)) is None

    def test_전환점이_하나도_없으면_없다(self):
        assert _run_of([], MONDAY, time(12, 0)) is None


class TestReadsItself:
    """목록을 인자로 받지 않고 **좌표로 스스로 읽는가** — 이 판이 바꾼 전제다."""

    def test_넘긴_경계가_포트까지_그대로_간다(self):
        # 매장 경계가 중간에서 사라지면 남의 매장 존의 시간표로 판정이 돈다.
        repository = FakeZoneScheduleRepository(_weekday_schedule())

        ZoneScheduleService(repository).run_of(
            store_id=STORE_ID, zone_id=ZONE_ID, iso_weekday=MONDAY, at=time(12, 0)
        )

        assert repository.reads == [(STORE_ID, ZONE_ID)]

    def test_설정_온도를_읽는데_조회는_한_번이다(self):
        # 목록이 비었는지와 지금 값을 한 목록에서 함께 본다 — 따로 읽으면 존마다 두 번이다.
        repository = FakeZoneScheduleRepository(_weekday_schedule())

        scheduled = ZoneScheduleService(repository).resolve_setpoint(
            store_id=STORE_ID, zone_id=ZONE_ID, iso_weekday=MONDAY, at=time(12, 0)
        )

        assert (scheduled.setpoint_c, len(repository.reads)) == (23, 1)


class TestSwitchInWindow:
    """창 `[start, end)` 안의 마지막 전환점.

    창이 전환점을 안 품으면 답이 `None` 이어야 한다. **5분 틱은 이제 이 슬롯을 안 쓴다** —
    매 틱이 좌표로 지금 값을 다시 쏘기 때문이고(`resolve_setpoint`), 그래서 여기서 재는 것은
    발사 정책이 아니라 구간 판정 자체다.
    """

    def test_창_안에_전환점이_없으면_아무것도_아니다(self):
        # 재단언 금지의 뿌리 — 07:00 구간 한가운데를 지나는 창은 "지금 23도" 를 알지만
        # 그것을 답으로 내지 않는다. 이 갈래가 무너지면 틱이 매번 다시 쏜다.
        found = _switch_in_window(_weekday_schedule(), _kst(day=24, hour=12), _kst(day=24, hour=12, minute=5))
        assert found is None

    def test_창_시작_정각의_전환점은_포함한다(self):
        found = _switch_in_window(_weekday_schedule(), _kst(day=24, hour=7), _kst(day=24, hour=7, minute=5))
        assert found is not None
        assert (found.at, found.setpoint_c) == (time(7, 0), 23)

    def test_창_끝_정각의_전환점은_다음_창_것이다(self):
        # 잇닿은 두 창이 같은 전환점을 두 번 집으면 같은 IR 이 두 번 나간다.
        found = _switch_in_window(_weekday_schedule(), _kst(day=24, hour=6, minute=55), _kst(day=24, hour=7))
        assert found is None

    def test_창_안에_둘이면_마지막_것이다(self):
        # 창이 끝난 시점에 도는 구간은 뒤엣것이다 — 앞엣것은 이미 덮인 값이라 안 쏜다.
        schedules = [_switch(time(7, 0), 23), _switch(time(7, 3), 26)]
        found = _switch_in_window(schedules, _kst(day=24, hour=7), _kst(day=24, hour=7, minute=5))
        assert found is not None
        assert (found.at, found.setpoint_c) == (time(7, 3), 26)

    def test_끄기_전환점도_전환이다(self):
        found = _switch_in_window(_weekday_schedule(), _kst(day=24, hour=20), _kst(day=24, hour=20, minute=5))
        assert found is not None
        assert found.setpoint_c is None

    def test_다른_요일의_전환점은_안_본다(self):
        # 8/24 는 월요일이라 화요일 전환점은 이 창에 안 걸린다.
        schedules = [_switch(time(7, 0), 23, iso_weekday=TUESDAY)]
        found = _switch_in_window(schedules, _kst(day=24, hour=7), _kst(day=24, hour=7, minute=5))
        assert found is None

    def test_자정을_넘는_창은_두_요일을_함께_본다(self):
        # 월 23:57 에 켜기, 화 00:01 에 끄기. 자정을 낀 창은 뒤엣것을 답으로 낸다 —
        # 좌표 슬롯 셋은 자정을 안 넘어서 이 물음에 답을 못 준다.
        schedules = [
            _switch(time(23, 57), 23, iso_weekday=MONDAY),
            _switch(time(0, 1), None, iso_weekday=TUESDAY),
        ]
        found = _switch_in_window(schedules, _kst(day=24, hour=23, minute=55), _kst(day=25, hour=0, minute=0))
        assert found is not None
        assert (found.iso_weekday, found.at) == (MONDAY, time(23, 57))

        found = _switch_in_window(schedules, _kst(day=25, hour=0, minute=0), _kst(day=25, hour=0, minute=5))
        assert found is not None
        assert (found.iso_weekday, found.at) == (TUESDAY, time(0, 1))

    def test_전환점이_하나도_없으면_아무것도_아니다(self):
        assert _switch_in_window([], _kst(day=24, hour=7), _kst(day=24, hour=7, minute=5)) is None

    def test_빈_창은_거절한다(self):
        # 답이 없는 것이 아니라 물음이 안 선 것이라 조용히 None 으로 접지 않는다.
        with pytest.raises(ValueError):
            _switch_in_window(_weekday_schedule(), _kst(day=24, hour=7), _kst(day=24, hour=7))

    def test_창을_늘려도_창_밖은_안_집는다(self):
        # 하루를 통째로 보는 창이면 그날 마지막 전환점이 답이다 — 다음 날은 안 본다.
        found = _switch_in_window(_weekday_schedule(), _kst(day=24, hour=0), _kst(day=25, hour=0))
        assert found is not None
        assert (found.at, found.setpoint_c) == (time(20, 0), None)

    def test_한_존을_한_번만_읽는다(self):
        # 창을 넓혀 날짜를 여러 개 밟아도 저장소 조회는 한 번이다 — 날마다 읽으면
        # 5분 틱이 존 수 × 날짜 수만큼 질의를 낸다.
        repository = FakeZoneScheduleRepository(_weekday_schedule())
        ZoneScheduleService(repository).switch_in_window(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            start=_kst(day=24, hour=0),
            end=_kst(day=24, hour=0) + timedelta(days=3),
        )
        assert repository.reads == [(STORE_ID, ZONE_ID)]


class TestSetpointsInWindow:
    """창에 펼친 계단 — 통계 탭이 실측 곡선 위에 겹쳐 그리는 재료.

    형제 `switch_in_window` 와 재료가 같고 답이 다르다: 저쪽은 창 안 **마지막** 전환점
    하나고 이쪽은 창을 지나는 **값의 흐름 전부**다. 그래서 여기서만 재야 하는 것이 셋이다 —
    창 시작을 지배하던 값이 첫 칸으로 서는가, 자정이 계단으로 서는가, 끄기가 칸으로 남는가.
    """

    def test_창_안에_전환점이_없으면_시작_값_한_칸만_나온다(self):
        # 화면이 창 왼쪽 끝을 그리는 근거가 이 한 칸이다 — 없으면 계단이 어디서 오는지
        # 알 길이 없어 그 창은 아예 안 그려진다.
        steps = _setpoints_in_window(
            _weekday_schedule(), _kst(day=24, hour=12), _kst(day=24, hour=12, minute=5)
        )

        assert steps == [(_kst(day=24, hour=12), 23)]

    def test_창_시작에_선_전환점은_첫_칸에_접힌다(self):
        # 07:00 은 그 순간을 지배하는 값이라 첫 칸이 이미 든다. 전환점으로 한 번 더 세우면
        # 같은 시각에 칸이 둘 서서 화면이 폭 0 인 계단을 그린다.
        steps = _setpoints_in_window(_weekday_schedule(), _kst(day=24, hour=7), _kst(day=24, hour=8))

        assert steps == [(_kst(day=24, hour=7), 23)]

    def test_창_끝에_선_전환점은_안_든다(self):
        # 앞은 포함 뒤는 배제 — 잇닿은 두 창이 같은 전환점을 두 번 집지 않는다.
        steps = _setpoints_in_window(
            _weekday_schedule(), _kst(day=24, hour=12), _kst(day=24, hour=14, minute=30)
        )

        assert steps == [(_kst(day=24, hour=12), 23)]

    def test_끄기_전환점이_값_없는_칸으로_남는다(self):
        # 걸러 내면 그 앞 칸의 23도가 다음 칸까지 이어져 꺼진 시간이 켜진 것으로 보인다.
        steps = _setpoints_in_window(_weekday_schedule(), _kst(day=24, hour=14), _kst(day=24, hour=15))

        assert steps == [(_kst(day=24, hour=14), 23), (_kst(day=24, hour=14, minute=30), None)]

    def test_자정을_넘으면_끄기로_떨어지고_다음_요일_시간표가_연다(self):
        # 각 요일은 00:00 에 꺼진 상태로 시작한다 — 그 칸을 안 세우면 화면이 월요일 값을
        # 화요일 아침까지 이어 그려, 같은 시각에 존 목록이 내는 "지금 꺼짐" 과 갈린다.
        schedules = [_switch(time(7, 0), 23), _switch(time(9, 0), 25, iso_weekday=TUESDAY)]

        steps = _setpoints_in_window(schedules, _kst(day=24, hour=22), _kst(day=25, hour=10))

        assert steps == [
            (_kst(day=24, hour=22), 23),
            (_kst(day=25, hour=0), None),
            (_kst(day=25, hour=9), 25),
        ]

    def test_자정에_진짜_전환점이_있으면_그것이_이긴다(self):
        # 같은 순간에 칸이 둘 설 수는 없다. 24시간 매장이 00:00 에 값을 적어 두는 모양이다.
        schedules = [_switch(time(7, 0), 23), _switch(time(0, 0), 24, iso_weekday=TUESDAY)]

        steps = _setpoints_in_window(schedules, _kst(day=24, hour=22), _kst(day=25, hour=2))

        assert steps == [(_kst(day=24, hour=22), 23), (_kst(day=25, hour=0), 24)]

    def test_시간표가_비면_첫_칸의_값이_없다(self):
        # 남의 매장 존도 여기로 온다 — 저장소가 빈 목록으로 답하고, 가르는 자리는 창구다.
        steps = _setpoints_in_window([], _kst(day=24, hour=12), _kst(day=25, hour=12))

        assert steps == [(_kst(day=24, hour=12), None)]

    def test_빈_창은_거절한다(self):
        # 형제 구간 슬롯과 같은 자리 — 답이 없는 것이 아니라 물음이 안 선 것이다.
        with pytest.raises(ValueError):
            _setpoints_in_window(_weekday_schedule(), _kst(day=24, hour=7), _kst(day=24, hour=7))
