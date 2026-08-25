"""domain/services/zone — 전환점 판정 셋의 경계 테스트.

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

시각을 안 받는 형태 자체도 여기서 지켜진다 — 이 파일은 `now` 를 안 쓴다. 목록은 인자가 아니라
**대역 저장소**가 낸다(`_service`) — 판정이 좌표로 스스로 읽는 것이 지금의 전제이고, DB 는 여전히
안 쓴다.

NOTE **좌표 충돌 판정은 여기에 없다.** 예전엔 `validate_no_conflict` 가 한 목록 안의
겹침을 미리 쟀는데, 저장이 편집 하나씩으로 바뀌면서(2026-08-24) 미리 잴 목록 자체가
사라졌다. 지금은 저장소가 **존 락 안에서** 그 좌표가 비었는지 보고 `ValueError` 를 낸다
(`ZoneScheduleRepository` 모듈 docstring).
"""

from datetime import time
from uuid import UUID, uuid4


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

    `reads` 는 **어느 좌표로 몇 번 읽었는지**를 적는다 — `resolve_setpoint` 가 `run_of` 를
    거쳐 한 번만 읽는지, 창구가 넘긴 경계가 포트까지 그대로 가는지를 재는 재료다.
    """

    def __init__(self, schedules: list[ZoneSchedule] | None = None):
        self.schedules = list(schedules or [])
        self.reads: list[tuple[UUID, UUID]] = []

    def find_all(self, *, store_id: UUID, zone_id: UUID) -> list[ZoneSchedule]:
        self.reads.append((store_id, zone_id))
        return sorted(self.schedules, key=lambda schedule: (schedule.iso_weekday, schedule.at))


def _service(schedules: list[ZoneSchedule]) -> ZoneScheduleService:
    return ZoneScheduleService(FakeZoneScheduleRepository(schedules))


def _resolve_setpoint(schedules: list[ZoneSchedule], iso_weekday: int, at: time) -> int | None:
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
        assert _resolve_setpoint(_weekday_schedule(), MONDAY, time(6, 59)) is None

    def test_전환점과_같은_시각은_그_값이다(self):
        # 경계 포함 — 5분 틱이 07:00 정각에 도는 물건이라 여기서 한 칸 밀리면 냉방이 늦는다.
        assert _resolve_setpoint(_weekday_schedule(), MONDAY, time(7, 0)) == 23

    def test_전환점_사이는_앞선_값이_이어진다(self):
        assert _resolve_setpoint(_weekday_schedule(), MONDAY, time(12, 0)) == 23

    def test_끄기_전환점_뒤는_꺼짐이다(self):
        assert _resolve_setpoint(_weekday_schedule(), MONDAY, time(15, 0)) is None

    def test_마지막_전환점_뒤도_그_값이_이어진다(self):
        # 자정까지 이어진다 — 마지막이 끄기라 밤새 꺼진 상태다.
        assert _resolve_setpoint(_weekday_schedule(), MONDAY, time(23, 59)) is None

    def test_마지막이_켜기면_자정까지_켜져_있다(self):
        schedules = [_switch(time(10, 0), 23), _switch(time(18, 0), 26)]
        assert _resolve_setpoint(schedules, MONDAY, time(23, 59)) == 26

    def test_다른_요일의_전환점은_안_본다(self):
        schedules = [_switch(time(7, 0), 23, iso_weekday=TUESDAY)]
        assert _resolve_setpoint(schedules, MONDAY, time(12, 0)) is None

    def test_전환점이_하나도_없으면_꺼짐이다(self):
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
    """`resolve_setpoint` 와 같은 술어인데 **좌표를 낸다** — 그 run 을 고칠 자리가 쓴다."""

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
        # `resolve_setpoint` 는 `run_of` 가 낸 것에서 값만 꺼낸다 — 따로 읽으면 두 번이다.
        repository = FakeZoneScheduleRepository(_weekday_schedule())

        setpoint_c = ZoneScheduleService(repository).resolve_setpoint(
            store_id=STORE_ID, zone_id=ZONE_ID, iso_weekday=MONDAY, at=time(12, 0)
        )

        assert (setpoint_c, len(repository.reads)) == (23, 1)
