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
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.values.rule import ZoneScheduleRule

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
