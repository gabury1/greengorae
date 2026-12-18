"""domain/services/zone — 전환점 판정의 경계 테스트.

한 인스턴스로는 못 답하는 것만 여기 있다 — 값 규칙(18~30 · 요일 · 끄기)은
`tests/unit/test_zone_schedule_entity.py` 가 진다. 여기서 못박는 것은 다섯이다.

1. **경계가 둘로 갈렸는가** — `run_of` 는 같은 시각을 포함하고 `next_switch` 는 포함하지
   않는다. 한쪽으로 몰면 전환점 위에 정확히 선 시각이 둘 다에 잡히거나 둘 다에서
   빠진다. 5분 틱이 정각에 도는 물건이라 그 시각이 늘 경계에 선다.
2. **앞선 전환점이 없으면 빈손인가** — *"각 요일은 00:00 에 꺼진 상태로 시작한다"* 는 규칙이
   판정으로 실재하는지. 이 규칙이 없으면 전날 마지막 값이 새벽까지 이어진다. 그 빈손을 끄기로
   읽는 것은 부르는 쪽이다(5분 틱).
3. **요일이 서로 안 샌다** — 목록은 한 존의 이레치가 섞여 온다.
4. **겹침을 저장 전에 잡는가** — PK 가 막긴 하지만 그쪽은 트랜잭션을 통째로 못 쓰게 만들어
   무번역 500 이 된다.
5. **자정 전환점이 그 요일을 여는가** — 요일 경계가 규칙에서 데이터로 옮겨 온 자리다
   (2026-09-16). `00:00` 에 적힌 값이 그 요일의 시작 상태이고, 그 행이 없는 존은 끄기로
   떨어진다.

목록은 인자가 아니라 **대역 저장소**가 낸다(`_service`) — 판정이 좌표로 스스로 읽는 것이 지금의
전제이고, DB 는 여전히 안 쓴다.

NOTE **좌표 슬롯 둘은 여전히 시각을 안 받는다** — `_run_of`·`_next_switch`
를 거치는 테스트에 `now` 가 없다. 시각이 들어오는 것은 구간 슬롯(`setpoints_in_window`)
하나뿐이고, 그쪽은 창의 양 끝이 곧 인자라 요일·시각 한 벌로는 물음이 안 선다. 그 창은
**이미 KST 로 접힌 값**이라 이 파일도 KST 로 만들어 넘긴다 — 접는 것은 `now` 를 쥔 바깥의
일이다.

NOTE **`switch_in_window` 를 재던 표 열둘이 2026-09-16 에 슬롯과 함께 걷혔다.** *"그 구간에
전환이 있었나"* 는 **전환점에서만 쏘던** 5분 틱의 물음이었는데, 그 틱이 좌표를 묻는 쪽으로 바뀌면서
프로덕션 호출자가 0이 됐고 이 파일의 표만 그 슬롯을 살려 두고 있었다.

NOTE **`resolve_setpoint` 를 재던 표 아홉도 같은 날 슬롯과 함께 걷혔다.** 값 하나만 내주던
슬롯이라 *"답이 끄기"* 와 *"앞선 전환점이 아예 없다"* 가 한 `None` 으로 접혔는데, 5분 틱이 그
둘을 갈라야 하게 되면서(깨진 존을 관측 로그로 낸다) 마지막 호출자가 `run_of` 로 옮겨 갔다.
그 아홉이 재던 판정은 `TestRunOf` 가 같은 목록으로 이어서 잰다.

NOTE **좌표 충돌 판정은 여기에 없다.** 예전엔 `validate_no_conflict` 가 한 목록 안의
겹침을 미리 쟀는데, 저장이 편집 하나씩으로 바뀌면서(2026-08-24) 미리 잴 목록 자체가
사라졌다. 지금은 저장소가 **존 락 안에서** 그 좌표가 비었는지 보고 `ValueError` 를 낸다
(`ZoneScheduleRepository` 모듈 docstring).
"""

from datetime import datetime, time, timedelta
from uuid import UUID, uuid4

import pytest

from app.common.clock import KST
from app.core.domain.models.zone.schedule import ZoneSchedule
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
        return sorted(
            (schedule for schedule in self.schedules if schedule.zone_id == zone_id),
            key=lambda schedule: (schedule.iso_weekday, schedule.at),
        )

    def find_on_weekday_for_stores(self, *, store_ids: list[UUID], iso_weekday: int) -> list[ZoneSchedule]:
        self.reads.append((tuple(store_ids), iso_weekday))
        return [schedule for schedule in self.schedules if schedule.iso_weekday == iso_weekday]


def _service(schedules: list[ZoneSchedule]) -> ZoneScheduleService:
    return ZoneScheduleService(FakeZoneScheduleRepository(schedules))


def _run_of(schedules: list[ZoneSchedule], iso_weekday: int, at: time) -> ZoneSchedule | None:
    """좌표는 이 파일 어디서나 같아서 여기 한 번만 적는다 — 재는 것은 요일·시각뿐이다."""
    return _service(schedules).run_of(store_id=STORE_ID, zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at)


def _next_switch(schedules: list[ZoneSchedule], iso_weekday: int, at: time) -> ZoneSchedule | None:
    return _service(schedules).next_switch(store_id=STORE_ID, zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at)


def _switch(at: time, setpoint_c: int | None, *, iso_weekday: int = MONDAY) -> ZoneSchedule:
    return ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=iso_weekday, at=at, setpoint_c=setpoint_c)


def _setpoints_in_window(
    schedules: list[ZoneSchedule], start: datetime, end: datetime
) -> list[tuple[datetime, int | None]]:
    return _service(schedules).setpoints_in_window(store_id=STORE_ID, zone_id=ZONE_ID, start=start, end=end)


def _kst(*, day: int, hour: int, minute: int = 0) -> datetime:
    """2026-08 의 어느 날 KST. 8/24 가 월요일이라 `day` 를 그 주에서 고른다."""
    return datetime(2026, 8, day, hour, minute, tzinfo=KST)


def _weekday_schedule() -> list[ZoneSchedule]:
    """고객 매장 평일 한 벌 — 이관이 실제로 만드는 네 전환점이고 순서가 섞여 있다."""
    return [
        _switch(time(20, 0), None),
        _switch(time(7, 0), 23),
        _switch(time(16, 0), 23),
        _switch(time(14, 30), None),
    ]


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
        # 마이그레이션이 못 미친 존이나 옛 데이터가 여기로 온다. 부르는 쪽(5분 틱)은 이
        # `None` 을 끄기로 쏘면서 관측 로그를 한 줄 낸다.
        assert _run_of([], MONDAY, time(12, 0)) is None

    def test_자정_전환점이_있으면_그_값이_요일을_연다(self):
        # 이 판이 세운 모양이다 — 00:00 에 켜기를 적은 요일은 새벽부터 그 값으로 돈다.
        schedules = [_switch(time(0, 0), 24), _switch(time(7, 0), 23)]
        run = _run_of(schedules, MONDAY, time(0, 5))
        assert (run.at, run.setpoint_c) == (time(0, 0), 24)

    def test_마지막_전환점_뒤도_그_값이_이어진다(self):
        # 자정까지 이어진다 — 이 시간표는 마지막이 끄기라 밤새 꺼진 상태다.
        run = _run_of(_weekday_schedule(), MONDAY, time(23, 59))
        assert (run.at, run.setpoint_c) == (time(20, 0), None)

    def test_마지막이_켜기면_자정까지_켜져_있다(self):
        schedules = [_switch(time(10, 0), 23), _switch(time(18, 0), 26)]
        assert _run_of(schedules, MONDAY, time(23, 59)).setpoint_c == 26


class TestRunsOf:
    """여러 존을 한 번에 — 존마다 `run_of` 와 같은 답을 한 번 읽어 낸다."""

    OTHER_ZONE_ID = uuid4()
    EMPTY_ZONE_ID = uuid4()

    def _schedules(self) -> list[ZoneSchedule]:
        other = [
            ZoneSchedule.of_value(
                zone_id=self.OTHER_ZONE_ID, iso_weekday=MONDAY, at=time(9, 0), setpoint_c=25
            ),
            ZoneSchedule.of_value(
                zone_id=self.OTHER_ZONE_ID, iso_weekday=TUESDAY, at=time(6, 0), setpoint_c=24
            ),
        ]
        # 다른 요일에만 전환점이 있는 존 — 그 요일에는 지금 구간이 없다.
        empty = [ZoneSchedule.of_value(zone_id=self.EMPTY_ZONE_ID, iso_weekday=TUESDAY, at=time(1, 0))]
        return [*_weekday_schedule(), *other, *empty]

    @pytest.mark.parametrize("at", [time(0, 0), time(6, 59), time(7, 0), time(12, 0), time(23, 59)])
    def test_존마다_run_of_와_같다(self, at):
        service = _service(self._schedules())

        runs = service.runs_of(store_ids=[STORE_ID], iso_weekday=MONDAY, at=at)

        for zone_id in (ZONE_ID, self.OTHER_ZONE_ID, self.EMPTY_ZONE_ID):
            assert runs.get(zone_id) == service.run_of(
                store_id=STORE_ID, zone_id=zone_id, iso_weekday=MONDAY, at=at
            )

    def test_지금_구간이_없는_존은_키가_없다(self):
        runs = _service(self._schedules()).runs_of(store_ids=[STORE_ID], iso_weekday=MONDAY, at=time(8, 0))
        assert set(runs) == {ZONE_ID}

    def test_한_번만_읽는다(self):
        repository = FakeZoneScheduleRepository(self._schedules())
        ZoneScheduleService(repository).runs_of(store_ids=[STORE_ID], iso_weekday=MONDAY, at=time(12, 0))
        assert repository.reads == [((STORE_ID,), MONDAY)]


class TestReadsItself:
    """목록을 인자로 받지 않고 **좌표로 스스로 읽는가** — 이 판이 바꾼 전제다.

    스스로 읽으므로 **몇 번 읽는지가 이 서비스의 성질**이 됐다. 좌표 슬롯은 존당 한 번이고,
    날짜를 밟는 구간 슬롯은 창이 길어져도 그 수가 안 늘어야 한다.
    """

    def test_넘긴_경계가_포트까지_그대로_간다(self):
        # 매장 경계가 중간에서 사라지면 남의 매장 존의 시간표로 판정이 돈다.
        repository = FakeZoneScheduleRepository(_weekday_schedule())

        ZoneScheduleService(repository).run_of(
            store_id=STORE_ID, zone_id=ZONE_ID, iso_weekday=MONDAY, at=time(12, 0)
        )

        assert repository.reads == [(STORE_ID, ZONE_ID)]

    def test_창이_며칠에_걸쳐도_조회_수가_안_늘어난다(self):
        """날짜를 밟는 슬롯이 날마다 읽으면 조회가 **창의 날짜 수만큼** 늘어난다.

        통계 탭이 한 주치 창을 물으면 그것이 존마다 일곱 번이다. 그래서 재는 것은 절대
        횟수가 아니라 **창이 길어져도 그 수가 안 변하는가**다 — 하루 안에 든 창과 나흘에
        걸친 창을 같은 시간표로 재서 견준다.
        """
        one_day = FakeZoneScheduleRepository(_weekday_schedule())
        ZoneScheduleService(one_day).setpoints_in_window(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            start=_kst(day=24, hour=1),
            end=_kst(day=24, hour=23),
        )

        four_days = FakeZoneScheduleRepository(_weekday_schedule())
        ZoneScheduleService(four_days).setpoints_in_window(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            start=_kst(day=24, hour=1),
            end=_kst(day=24, hour=1) + timedelta(days=4),
        )

        assert four_days.reads == one_day.reads


class TestSetpointsInWindow:
    """창에 펼친 계단 — 통계 탭이 실측 곡선 위에 겹쳐 그리는 재료.

    좌표 슬롯 셋(`resolve_setpoint`·`run_of`·`next_switch`)과 재료가 같고 답이 다르다:
        저쪽은 한 좌표의 답 하나고 이쪽은 창을 지나는 **값의 흐름 전부**다. 그래서 여기서만
        재야 하는 것이 셋이다 — 창 시작을 지배하던 값이 첫 칸으로 서는가, 자정이 계단으로
        서는가, 끄기가 칸으로 남는가.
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
