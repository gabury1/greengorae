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

from app.core.adapters.outbound.persistence.orm.zone_schedule import ZoneScheduleRow
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.values.rule import ZoneScheduleRule
from app.core.ports.contracts.zone import ZoneWithAirconsView
from tests.conftest import make_aircon
from tests.unit import test_dispatch_zone_schedule as dispatch_bench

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
