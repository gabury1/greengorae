"""시간표 전환점 종류 `MANUAL`(자동제어 중지) — 이 종류 하나가 지나는 자리를 한 파일에 모은다.

`MANUAL` 구간은 **서버가 아무 명령도 쏘지 않는 시간대**다. 끄기(`OFF`)와 값 모양이 같아
(`setpoint_c`·`rule` 이 둘 다 없다) 종류를 안 보고 값만 보는 자리는 전부 끄기로 떨어진다 —
그래서 종류를 보는 자리마다 이 파일이 한 겹씩 잰다.

대역은 각 부품의 기존 테스트 파일에서 빌려 쓴다(`_Bench`·`world` 등). 그쪽 시나리오
사이에 끼워 넣지 않은 것은 이 종류의 테스트가 어디 있는지를 파일 하나로 답하기 위해서다.
"""

from datetime import time
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.common.error import AppException, ZoneErrorCode
from app.core.adapters.outbound.persistence.orm.zone_schedule import ZoneScheduleRow
from app.core.application.zone.zone.list_zones_usecase import MobileZoneListResult
from app.core.domain.models.feedback.enums import FeedbackType
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.values.rule import ZoneScheduleRule
from app.core.domain.services.zone.zone_schedule_feedback_service import HoldWindow
from app.core.ports.contracts.zone import ZoneWithAirconsView
from tests.conftest import make_aircon
from tests.unit import test_create_feedback as feedback_bench
from tests.unit import test_dispatch_zone_schedule as dispatch_bench
from tests.unit import test_expand_feedback_usecase as expand_bench
from tests.unit import test_zone_schedule_feedback_service as hold_bench
from tests.unit import test_zone_usecases as zone_bench

# 존 목록 대역의 세상(`world`·`store_id`)을 빌린다 — 픽스처는 이 모듈의 이름으로 보여야
# pytest 가 찾는다.
world = zone_bench.world
store_id = zone_bench.store_id

ZONE_ID = uuid4()

_RULE = ZoneScheduleRule.model_validate(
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


def _manual(at: time, *, iso_weekday: int = 1, zone_id=None, memo: str | None = None) -> ZoneSchedule:
    """`MANUAL` 전환점 하나. 값 모양에서는 이 종류가 안 나오므로 일반 생성자로 세운다."""
    return ZoneSchedule(
        zone_id=zone_id or ZONE_ID, iso_weekday=iso_weekday, at=at, kind=ScheduleKind.MANUAL, memo=memo
    )


# ---------------------------------------------------------------------------
# 어휘와 엔티티 불변식
# ---------------------------------------------------------------------------


class TestEntity:
    def test_문자열로도_읽힌다(self):
        assert ScheduleKind.MANUAL == "MANUAL"

    def test_온도도_규칙도_없이_선다(self):
        schedule = _manual(time(12, 0), memo="점심 피크")
        assert schedule.kind is ScheduleKind.MANUAL
        assert schedule.setpoint_c is None
        assert schedule.rule is None
        assert schedule.memo == "점심 피크"

    def test_온도가_실리면_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneSchedule(
                zone_id=ZONE_ID, iso_weekday=1, at=time(12, 0), kind=ScheduleKind.MANUAL, setpoint_c=24
            )

    def test_규칙이_실리면_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneSchedule(zone_id=ZONE_ID, iso_weekday=1, at=time(12, 0), kind=ScheduleKind.MANUAL, rule=_RULE)

    def test_값_모양에서는_이_종류가_나오지_않는다(self):
        # 온도도 규칙도 없는 모양은 끄기다 — 종류를 안 실은 편집이 자동제어 중지가 되는
        # 길이 없어야, 종류를 모르는 앱 빌드의 끄기 편집이 그대로 끄기로 남는다.
        assert ZoneSchedule.kind_of_value(setpoint_c=None, rule=None) is ScheduleKind.OFF
        assert ZoneSchedule.of_value(zone_id=ZONE_ID, iso_weekday=1, at=time(12, 0)).kind is ScheduleKind.OFF


class TestRowCheck:
    def test_짝_CHECK_선언에_이_종류의_갈래가_있다(self):
        # 멤버십 CHECK 는 어휘에서 조립돼 저절로 늘지만 짝 CHECK 는 손으로 적는다 — 빠지면
        # ORM 선언으로 세운 스키마에서 이 종류의 행이 저장되지 못한다.
        pair = next(
            constraint
            for constraint in ZoneScheduleRow.__table_args__
            if getattr(constraint, "name", None) == "ck_zone_schedules_kind_value"
        )
        assert "(kind = 'MANUAL' AND setpoint_c IS NULL AND rule IS NULL)" in str(pair.sqltext)


# ---------------------------------------------------------------------------
# 발사기 — 그 구간에는 끄기도 온도도 쏘지 않는다
# ---------------------------------------------------------------------------

# 발사기 대역의 기준 시각은 KST 화요일 07:05 다(`dispatch_bench.NOW`).
_TUESDAY = dispatch_bench.TUESDAY


def _obs(caplog, event: str) -> list[dict]:
    return [record._obs for record in caplog.records if getattr(record, "_obs", {}).get("event") == event]


class TestDispatch:
    @pytest.mark.asyncio
    async def test_그_구간에는_아무_명령도_나가지_않는다(self):
        # 07:00 에 자동제어를 멈춘 존이다. 값이 비어 있다고 끄기로 읽으면 5분마다 끄기가
        # 나가 사장님이 리모컨으로 켠 에어컨을 서버가 도로 끈다.
        bench = dispatch_bench._Bench(
            schedules=[_manual(time(7, 0), iso_weekday=_TUESDAY, zone_id=dispatch_bench.ZONE_ID)]
        )
        result = await bench.usecase.execute()
        assert bench.command_service.sent == []
        assert bench.command_repository.created == []
        assert result.zones_examined == 1
        assert result.zones_dispatched == 0
        assert result.commands_published == 0
        # 운영 모드가 수동인 것과는 다른 건너뛰기다 — 그 칸에 섞어 세지 않는다.
        assert result.zones_skipped_manual == 0

    @pytest.mark.asyncio
    async def test_구간이_시작돼도_직전_값을_거두는_명령을_쏘지_않는다(self):
        # 06:00 부터 23도로 돌던 존이 07:00 에 중지 구간으로 들어갔다 — 에어컨은 직전
        # 상태 그대로 남는다.
        bench = dispatch_bench._Bench(
            schedules=[
                dispatch_bench._switch(time(6, 0), 23),
                _manual(time(7, 0), iso_weekday=_TUESDAY, zone_id=dispatch_bench.ZONE_ID),
            ]
        )
        await bench.usecase.execute()
        assert bench.command_service.sent == []
        assert bench.command_repository.created == []

    @pytest.mark.asyncio
    async def test_건너뛴_존을_관측_로그로_남긴다(self, caplog):
        bench = dispatch_bench._Bench(
            schedules=[_manual(time(7, 0), iso_weekday=_TUESDAY, zone_id=dispatch_bench.ZONE_ID)]
        )
        with caplog.at_level("INFO"):
            await bench.usecase.execute()
        skipped = _obs(caplog, "zone_schedule_dispatch_manual_run")
        assert len(skipped) == 1
        assert skipped[0]["log_group"] == "control"
        assert skipped[0]["payload"]["zone_id"] == str(dispatch_bench.ZONE_ID)
        assert skipped[0]["payload"]["store_id"] == str(dispatch_bench.STORE_ID)
        # 명령을 낸 로그도, 운영 모드 건너뛰기 로그도 아니다.
        assert _obs(caplog, "zone_schedule_dispatch") == []
        assert _obs(caplog, "zone_schedule_dispatch_skipped") == []

    @pytest.mark.asyncio
    async def test_같은_매장의_옆_존은_정상_발사된다(self):
        paused_zone_id = uuid4()
        firing = make_aircon(dispatch_bench.STORE_ID, zone_id=dispatch_bench.ZONE_ID)
        paused = make_aircon(dispatch_bench.STORE_ID, zone_id=paused_zone_id)
        bench = dispatch_bench._Bench(
            schedules=[
                dispatch_bench._switch(time(7, 0), 23),
                _manual(time(7, 0), iso_weekday=_TUESDAY, zone_id=paused_zone_id),
            ],
            targets={
                str(firing.id): dispatch_bench._target(firing.id),
                str(paused.id): dispatch_bench._target(paused.id),
            },
        )
        bench.zone_queries.views_by_store[dispatch_bench.STORE_ID] = [
            ZoneWithAirconsView(zone=dispatch_bench._zone(), aircons=[firing]),
            ZoneWithAirconsView(zone=dispatch_bench._zone(zone_id=paused_zone_id), aircons=[paused]),
        ]

        result = await bench.usecase.execute()

        assert result.zones_examined == 2
        assert result.zones_dispatched == 1
        assert len(bench.command_service.sent) == 1
        assert bench.command_service.sent[0][1][0].payload == {"power": True, "temp": 23, "mode": 1}
        # 원장에 남은 것도 발사된 존의 에어컨 하나뿐이다.
        assert [command.aircon_id for command in bench.command_repository.created] == [firing.id]

    @pytest.mark.asyncio
    async def test_구간이_끝난_뒤_첫_틱에_다음_전환점의_값이_나간다(self):
        # 06:00 중지 · 07:00 24도 — 지금(07:05)은 24도 구간이다.
        bench = dispatch_bench._Bench(
            schedules=[
                _manual(time(6, 0), iso_weekday=_TUESDAY, zone_id=dispatch_bench.ZONE_ID),
                dispatch_bench._switch(time(7, 0), 24),
            ]
        )
        result = await bench.usecase.execute()
        assert result.zones_dispatched == 1
        assert bench.command_service.sent[0][1][0].payload == {"power": True, "temp": 24, "mode": 1}

    @pytest.mark.asyncio
    async def test_구간을_끄기가_끝내면_끄기가_나간다(self):
        bench = dispatch_bench._Bench(
            schedules=[
                _manual(time(6, 0), iso_weekday=_TUESDAY, zone_id=dispatch_bench.ZONE_ID),
                dispatch_bench._switch(time(7, 0), None),
            ]
        )
        await bench.usecase.execute()
        assert bench.command_service.sent[0][1][0].payload == {"power": False}

    @pytest.mark.asyncio
    async def test_그_구간의_존_때문에_실온을_읽지_않는다(self):
        bench = dispatch_bench._Bench(
            schedules=[_manual(time(7, 0), iso_weekday=_TUESDAY, zone_id=dispatch_bench.ZONE_ID)],
            readings={dispatch_bench.STORE_ID: [dispatch_bench._reading(dispatch_bench.ZONE_ID, 27.0)]},
        )
        await bench.usecase.execute()
        assert bench.reading_queries.asked == []

    @pytest.mark.asyncio
    async def test_운영_모드가_수동이면_그쪽_건너뛰기로_센다(self):
        # 운영 모드 게이트가 먼저다 — 시간표 종류와 운영 모드는 서로를 안 바꾼다.
        bench = dispatch_bench._Bench(
            schedules=[_manual(time(7, 0), iso_weekday=_TUESDAY, zone_id=dispatch_bench.ZONE_ID)],
            mode_rows={dispatch_bench.ZONE_ID: dispatch_bench._mode_row(OperationMode.MANUAL)},
        )
        result = await bench.usecase.execute()
        assert result.zones_skipped_manual == 1
        assert bench.command_service.sent == []


# ---------------------------------------------------------------------------
# 피드백 — 그 구간의 누름은 거절하고, 온도 구간의 조정은 그 전환점에서 멈춘다
# ---------------------------------------------------------------------------

# 피드백 대역의 누른 시각은 KST 12:00 이고(`feedback_bench.PRESS_AT`) 07:00 에 연다.
_TODAY = feedback_bench.TODAY
_OPEN = feedback_bench.OPEN_AT
_PRESS = feedback_bench.PRESS_AT


def _fb_manual(at: time) -> ZoneSchedule:
    return _manual(at, iso_weekday=_TODAY, zone_id=feedback_bench.ZONE_ID)


def _press(schedules, *, repository=None, changes=None, uow=None, hold_minutes=None):
    return feedback_bench.usecase(
        repository or feedback_bench.FakeFeedbackRepository(),
        feedback_bench._known_zone(),
        schedules,
        changes,
        uow,
    ).execute(
        feedback_bench.session(), FeedbackType.STEP_UP, feedback_bench.ZONE_ID, hold_minutes=hold_minutes
    )


def _kinds(schedules) -> dict[time, ScheduleKind]:
    return {s.at: s.kind for s in schedules.schedules if s.iso_weekday == _TODAY}


class TestFeedbackRejected:
    @pytest.mark.parametrize("hold_minutes", [None, 30])
    def test_그_구간에서_누르면_409로_거절하고_아무것도_안_남는다(self, hold_minutes):
        repository = feedback_bench.FakeFeedbackRepository()
        schedules = feedback_bench.FakeZoneScheduleRepository(
            [feedback_bench._sp(_OPEN, 24), _fb_manual(time(11, 0)), feedback_bench._sp(time(14, 0), 24)]
        )
        changes = feedback_bench.FakeZoneScheduleChangeRepository()

        with pytest.raises(AppException) as exc_info:
            _press(schedules, repository=repository, changes=changes, hold_minutes=hold_minutes)

        assert exc_info.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_MANUAL_RUN
        assert exc_info.value.status == 409
        # 접수증(`OFF_RUN`·`RULE_RUN`)이 아니라 거절이다 — 피드백 행도 남지 않는다.
        assert repository.recorded is None
        assert schedules.writes == []
        assert changes.recorded == []
        assert _kinds(schedules)[time(11, 0)] is ScheduleKind.MANUAL

    def test_누른_시각에_그_전환점이_서_있어도_거절한다(self):
        # 12:00 정각이 구간의 시작이다 — 같은 시각은 그 전환점이 지배한다.
        repository = feedback_bench.FakeFeedbackRepository()
        schedules = feedback_bench.FakeZoneScheduleRepository(
            [feedback_bench._sp(_OPEN, 24), _fb_manual(_PRESS)]
        )

        with pytest.raises(AppException) as exc_info:
            _press(schedules, repository=repository)

        assert exc_info.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_MANUAL_RUN
        assert repository.recorded is None
        assert schedules.writes == []

    def test_구간이_끝난_뒤의_누름은_그대로_조정한다(self):
        schedules = feedback_bench.FakeZoneScheduleRepository(
            [_fb_manual(_OPEN), feedback_bench._sp(time(11, 0), 24)]
        )

        result = _press(schedules)

        assert result.schedule.outcome == "APPLIED"
        assert result.schedule.setpoint_c == 25

    def test_락을_잡는_사이에_그_구간이_되면_같은_코드로_거절하고_되감는다(self):
        """계획할 때는 설정 온도였는데, 락을 잡아 보니 그 사이 자동제어 중지로 바뀌었다."""
        repository = feedback_bench.FakeFeedbackRepository()
        schedules = feedback_bench.LockObservingScheduleRepository(
            [feedback_bench._sp(_OPEN, 24), feedback_bench._sp(time(18, 0), 22)]
        )

        def become_manual() -> None:
            schedules.schedules[0] = _fb_manual(_OPEN)

        schedules.on_lock = become_manual
        changes = feedback_bench.FakeZoneScheduleChangeRepository()
        uow = feedback_bench.RewindingUnitOfWork(repository, schedules, changes)

        with pytest.raises(AppException) as exc_info:
            _press(schedules, repository=repository, changes=changes, uow=uow)

        assert exc_info.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_MANUAL_RUN
        assert repository.recorded is None
        assert schedules.writes == []
        assert changes.recorded == []
        assert (uow.committed, uow.rolled_back) == (0, 1)

    def test_락을_잡는_사이에_뒤_전환점이_그_종류가_되면_사실에_맞는_문구로_거절한다(self):
        """밀기로 고른 18:00 이 락 안에서 보니 자동제어 중지다 — 꺼진 것도 규칙도 아니다."""
        repository = feedback_bench.FakeFeedbackRepository()
        schedules = feedback_bench.LockObservingScheduleRepository(
            [feedback_bench._sp(_OPEN, 24), feedback_bench._sp(time(18, 0), 22)]
        )

        def become_manual() -> None:
            schedules.schedules[1] = _fb_manual(time(18, 0))

        schedules.on_lock = become_manual
        uow = feedback_bench.RewindingUnitOfWork(repository, schedules)

        with pytest.raises(AppException) as exc_info:
            _press(schedules, repository=repository, uow=uow)

        assert exc_info.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_LIMIT_REACHED
        assert "자동제어" in exc_info.value.detail
        assert "꺼져" not in exc_info.value.detail
        assert "규칙" not in exc_info.value.detail
        assert repository.recorded is None


class TestFeedbackWindow:
    """온도 구간에서 누른 조정이 뒤따르는 `MANUAL` 전환점에서 멈춘다 — 유지 시간이 없는 경로."""

    def test_그_전환점에서_멈추고_그_뒤는_안_민다(self):
        schedules = feedback_bench.FakeZoneScheduleRepository(
            [
                feedback_bench._sp(_OPEN, 24),
                _fb_manual(time(13, 0)),
                feedback_bench._sp(time(15, 0), 24),
                feedback_bench._sp(time(20, 0), None),
            ]
        )

        result = _press(schedules)

        assert result.schedule.outcome == "APPLIED"
        assert result.schedule.setpoint_c == 25
        assert result.schedule.effective_until == time(13, 0)
        assert result.schedule.interrupted_by_off_run is False
        assert result.schedule.stopped_by_rule is False
        assert schedules.writes == [("create", (_TODAY, _PRESS))]
        assert feedback_bench._table(schedules)[time(15, 0)] == 24, "구간 뒤의 15:00 은 밀리면 안 된다"
        assert _kinds(schedules)[time(13, 0)] is ScheduleKind.MANUAL

    def test_그_전환점_앞의_설정_온도는_같이_민다(self):
        schedules = feedback_bench.FakeZoneScheduleRepository(
            [
                feedback_bench._sp(_OPEN, 24),
                feedback_bench._sp(time(12, 30), 23),
                _fb_manual(time(13, 0)),
                feedback_bench._sp(time(15, 0), 24),
            ]
        )

        result = _press(schedules)

        assert schedules.writes == [("create", (_TODAY, _PRESS)), ("update", (_TODAY, time(12, 30)))]
        assert feedback_bench._table(schedules) == {
            _OPEN: 24,
            _PRESS: 25,
            time(12, 30): 24,
            time(13, 0): None,
            time(15, 0): 24,
        }
        assert result.schedule.effective_until == time(13, 0)

    def test_그_전환점_앞에_낀_끄기는_끊김으로_센다(self):
        schedules = feedback_bench.FakeZoneScheduleRepository(
            [
                feedback_bench._sp(_OPEN, 24),
                feedback_bench._sp(time(12, 20), None),
                feedback_bench._sp(time(12, 40), 23),
                _fb_manual(time(13, 0)),
                feedback_bench._sp(time(15, 0), 24),
            ]
        )

        result = _press(schedules)

        assert result.schedule.effective_until == time(13, 0)
        assert result.schedule.interrupted_by_off_run is True
        assert result.schedule.stopped_by_rule is False

    def test_그_전환점_앞에서_꺼지면_그_끄기에서_닫힌다(self):
        # 밀 설정 온도가 없고 12:30 에 꺼진다 — 닫는 것은 그 끄기이고, 끝 자체라 끊김이 아니다.
        schedules = feedback_bench.FakeZoneScheduleRepository(
            [feedback_bench._sp(_OPEN, 24), feedback_bench._sp(time(12, 30), None), _fb_manual(time(13, 0))]
        )

        result = _press(schedules)

        assert result.schedule.effective_until == time(12, 30)
        assert result.schedule.interrupted_by_off_run is False

    def test_규칙이_먼저_오면_규칙에서_멈춘다(self):
        schedules = feedback_bench.FakeZoneScheduleRepository(
            [
                feedback_bench._sp(_OPEN, 24),
                feedback_bench._rule_switch(time(12, 30), feedback_bench.SAMPLE_RULE),
                _fb_manual(time(13, 0)),
            ]
        )

        result = _press(schedules)

        assert result.schedule.effective_until == time(12, 30)
        assert result.schedule.stopped_by_rule is True

    def test_그_전환점이_먼저_오면_뒤의_규칙은_멈춘_이유가_아니다(self):
        schedules = feedback_bench.FakeZoneScheduleRepository(
            [
                feedback_bench._sp(_OPEN, 24),
                _fb_manual(time(12, 30)),
                feedback_bench._rule_switch(time(13, 0), feedback_bench.SAMPLE_RULE),
                feedback_bench._sp(time(15, 0), 24),
            ]
        )

        result = _press(schedules)

        assert result.schedule.effective_until == time(12, 30)
        assert result.schedule.stopped_by_rule is False
        assert schedules.writes == [("create", (_TODAY, _PRESS))]


class TestFeedbackHoldWindow:
    """유지 시간이 있는 경로 — 창 안의 `MANUAL` 전환점에서 멈추고 복귀를 안 세운다."""

    def test_창_안의_그_전환점에서_멈추고_복귀가_없다(self):
        schedules = feedback_bench.FakeZoneScheduleRepository(
            [feedback_bench._sp(_OPEN, 24), _fb_manual(time(12, 30)), feedback_bench._sp(time(18, 0), 22)]
        )

        result = _press(schedules, hold_minutes=60)

        # 13:00 복귀 전환점이 서면 자동제어를 멈춘 구간 한가운데에 온도 명령이 나간다.
        assert schedules.writes == [("create", (_TODAY, _PRESS))]
        assert feedback_bench._table(schedules) == {
            _OPEN: 24,
            _PRESS: 25,
            time(12, 30): None,
            time(18, 0): 22,
        }
        assert result.schedule.outcome == "APPLIED"
        assert result.schedule.effective_until == time(12, 30)
        assert (result.schedule.interrupted_by_off_run, result.schedule.stopped_by_rule) == (False, False)

    def test_창이_그_전환점_앞에서_끝나면_평소대로_복귀한다(self):
        schedules = feedback_bench.FakeZoneScheduleRepository(
            [feedback_bench._sp(_OPEN, 24), _fb_manual(time(14, 0))]
        )

        result = _press(schedules, hold_minutes=60)

        assert schedules.writes == [("create", (_TODAY, _PRESS)), ("create", (_TODAY, time(13, 0)))]
        assert result.schedule.effective_until == time(13, 0)

    def test_창_끝이_그_전환점이면_복귀를_안_세운다(self):
        schedules = feedback_bench.FakeZoneScheduleRepository(
            [feedback_bench._sp(_OPEN, 24), _fb_manual(time(13, 0))]
        )

        result = _press(schedules, hold_minutes=60)

        assert schedules.writes == [("create", (_TODAY, _PRESS))]
        assert result.schedule.effective_until == time(13, 0)
        assert _kinds(schedules)[time(13, 0)] is ScheduleKind.MANUAL


def _hold_manual(at: time) -> ZoneSchedule:
    return _manual(at, iso_weekday=hold_bench.MONDAY, zone_id=hold_bench.ZONE_ID)


class TestPlanHold:
    """도메인 `plan_hold` — 창 안의 `MANUAL` 전환점이 경계다."""

    def test_창_안의_그_전환점에서_멈추고_복귀가_없다(self):
        window = hold_bench._plan_hold(
            time(14, 0),
            60,
            [
                hold_bench._switch(time(14, 10), 23),
                _hold_manual(time(14, 30)),
                hold_bench._switch(time(14, 45), 22),
            ],
        )

        assert window is not None
        # 그 전환점 뒤의 14:45 는 안 민다.
        assert [switch.at for switch in window.later] == [time(14, 10)]
        assert window == HoldWindow(
            later=window.later,
            restore_at=None,
            effective_until=time(14, 30),
            interrupted_by_off_run=False,
            stopped_by_rule=False,
        )

    def test_그_전환점_앞의_끄기는_여전히_잡힌다(self):
        window = hold_bench._plan_hold(
            time(14, 0),
            60,
            [
                hold_bench._switch(time(14, 10), None),
                hold_bench._switch(time(14, 20), 23),
                _hold_manual(time(14, 30)),
            ],
        )

        assert window is not None
        assert [switch.at for switch in window.later] == [time(14, 20)]
        assert (window.effective_until, window.interrupted_by_off_run) == (time(14, 30), True)
        assert window.restore_at is None

    def test_그_전환점_앞에서_꺼지면_그_끄기에서_닫힌다(self):
        window = hold_bench._plan_hold(
            time(14, 0), 60, [hold_bench._switch(time(14, 10), None), _hold_manual(time(14, 30))]
        )

        assert window is not None
        assert (window.effective_until, window.interrupted_by_off_run) == (time(14, 10), False)
        assert window.restore_at is None

    def test_규칙이_먼저_오면_규칙에서_멈춘다(self):
        window = hold_bench._plan_hold(
            time(14, 0), 60, [hold_bench._rule_switch(time(14, 20)), _hold_manual(time(14, 30))]
        )

        assert window is not None
        assert (window.effective_until, window.stopped_by_rule) == (time(14, 20), True)

    def test_그_전환점이_먼저_오면_뒤의_규칙은_멈춘_이유가_아니다(self):
        window = hold_bench._plan_hold(
            time(14, 0), 60, [_hold_manual(time(14, 20)), hold_bench._rule_switch(time(14, 30))]
        )

        assert window is not None
        assert (window.effective_until, window.stopped_by_rule) == (time(14, 20), False)
        assert window.restore_at is None

    def test_창_끝의_그_전환점은_창_밖이라_복귀_자리만_차지한다(self):
        window = hold_bench._plan_hold(time(14, 0), 60, [_hold_manual(time(15, 0))])

        assert window == HoldWindow(
            later=[],
            restore_at=None,
            effective_until=time(15, 0),
            interrupted_by_off_run=False,
            stopped_by_rule=False,
        )


class TestExpand:
    def test_확장은_그_종류의_전환점을_건드리지_않는다(self):
        # 확장은 같은 온도이던 전환점을 값으로 고른다 — 값이 없는 전환점은 대상이 못 된다.
        manual = _manual(time(12, 0), iso_weekday=expand_bench.TUE, zone_id=expand_bench.ZONE_ID)
        world = expand_bench._pressed_world([*expand_bench._weekday_schedules(), manual])

        result = expand_bench._expand(world)

        assert (expand_bench.TUE, time(12, 0)) not in [
            (entry.iso_weekday, entry.at) for entry in result.entries
        ]
        assert ("update", (expand_bench.TUE, time(12, 0))) not in world["schedules"].writes
        stored = next(
            schedule
            for schedule in world["schedules"].schedules
            if (schedule.iso_weekday, schedule.at) == (expand_bench.TUE, time(12, 0))
        )
        assert stored == manual


# ---------------------------------------------------------------------------
# 존 목록 — 그 구간의 존은 종류만 `MANUAL` 이고 운영 모드는 그대로다
# ---------------------------------------------------------------------------

# 존 목록 대역의 기준 시각은 KST 금요일 18:00 이다(`zone_bench.NOW`).
_FRIDAY = zone_bench.KST_WEEKDAY_OF_NOW


def _zone_manual(zone_id, at: time) -> ZoneSchedule:
    return _manual(at, iso_weekday=_FRIDAY, zone_id=zone_id)


class TestZoneList:
    def test_지금_구간의_종류가_그대로_실리고_값_칸은_빈다(self, world, store_id):
        zone = zone_bench._open_zone(world, store_id)
        world["schedule_queries"].schedules[zone.id] = [
            zone_bench._switch(zone.id, _FRIDAY, time(7, 0), 26),
            _zone_manual(zone.id, time(12, 0)),
            zone_bench._switch(zone.id, _FRIDAY, time(22, 0), 24),
        ]
        # 실온이 있어도 이 구간은 규칙 판정을 하지 않는다.
        world["store_queries"].aircon_snapshots = [zone_bench._reading(zone.id, 27.0)]

        item = zone_bench._list(world, store_id).items[0]

        assert item.schedule_kind is ScheduleKind.MANUAL
        assert item.setpoint_c is None
        assert item.rule is None
        assert item.rule_status is None
        # 구간을 끝내는 다음 전환점은 평소대로 실린다.
        assert zone_bench._next_of(item) == (time(22, 0), ScheduleKind.SETPOINT, 24)

    def test_운영_모드는_그_구간에도_지시가_없으면_AUTO다(self, world, store_id):
        zone = zone_bench._open_zone(world, store_id)
        world["schedule_queries"].schedules[zone.id] = [_zone_manual(zone.id, time(12, 0))]

        item = zone_bench._list(world, store_id).items[0]

        # 시간표 종류와 운영 모드는 철자만 같고 서로 다른 칸이다.
        assert item.operation_mode.mode is OperationMode.AUTO
        assert item.schedule_kind is ScheduleKind.MANUAL

    def test_다음_전환점이_그_종류면_종류만_실리고_온도는_없다(self, world, store_id):
        zone = zone_bench._open_zone(world, store_id)
        world["schedule_queries"].schedules[zone.id] = [
            zone_bench._switch(zone.id, _FRIDAY, time(7, 0), 26),
            _zone_manual(zone.id, time(22, 0)),
        ]

        item = zone_bench._list(world, store_id).items[0]

        assert item.schedule_kind is ScheduleKind.SETPOINT
        assert zone_bench._next_of(item) == (time(22, 0), ScheduleKind.MANUAL, None)

    def test_점주_앱_한_줄에_문자열_MANUAL로_나간다(self, world, store_id):
        zone = zone_bench._open_zone(world, store_id)
        world["schedule_queries"].schedules[zone.id] = [
            _zone_manual(zone.id, time(12, 0)),
            _zone_manual(zone.id, time(22, 0)),
        ]

        folded = MobileZoneListResult.of(zone_bench._list(world, store_id))
        dumped = folded.model_dump(mode="json")["items"][0]

        assert dumped["schedule_kind"] == "MANUAL"
        assert dumped["next_schedule_kind"] == "MANUAL"
        assert dumped["next_switch_at"] == "22:00:00"
        assert (dumped["setpoint_c"], dumped["next_setpoint_c"]) == (None, None)
        assert (dumped["rule"], dumped["rule_status"]) == (None, None)
        assert dumped["operation_mode"]["mode"] == "AUTO"
