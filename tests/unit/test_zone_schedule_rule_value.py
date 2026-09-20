"""domain/models/zone/values — `ZoneScheduleRule`·`RuleCondition` 값 규칙 테스트(S3).

정본 문서(`시간표 규칙 스키마·API.md`) §3 "검증" 표의 여덟 가지와, 그중 **DB CHECK 가
못 잡는 셋**(`threshold_c` 소수 · 하한(AT_MOST)이 상한(AT_LEAST) 이상으로 역전 · 조건 키
누락)을 여기서 반드시 잡는다 — 실측(정본 문서 §3 하단 표)에서 이 셋은 로컬 PostgreSQL 17
CHECK 를 그냥 통과했다. DB 쪽 매트릭스(CHECK 가 잡는 나머지 열다섯)는
`tests/integration/test_zone_schedules_migration_db.py` 가 잰다.
"""

import pytest
from pydantic import ValidationError

from app.core.domain.models.zone.enums.rule_action import RuleAction
from app.core.domain.models.zone.enums.rule_comparison import RuleComparison
from app.core.domain.models.zone.values.rule import (
    MAX_RULE_SETPOINT_C,
    MIN_RULE_SETPOINT_C,
    RuleCondition,
    ZoneScheduleRule,
)


def _condition(
    *,
    id: str = "high-temp",
    comparison: RuleComparison = RuleComparison.AT_LEAST,
    threshold_c: int = 25,
    action: RuleAction = RuleAction.SETPOINT,
    setpoint_c: int | None = 23,
) -> dict:
    return {
        "id": id,
        "comparison": comparison,
        "threshold_c": threshold_c,
        "action": action,
        "setpoint_c": setpoint_c,
    }


class TestRuleConditionShape:
    def test_setpoint_행동은_설정_온도가_있어야_한다(self):
        with pytest.raises(ValidationError):
            RuleCondition.model_validate(_condition(action=RuleAction.SETPOINT, setpoint_c=None))

    def test_off_행동은_설정_온도가_없어야_한다(self):
        with pytest.raises(ValidationError):
            RuleCondition.model_validate(_condition(action=RuleAction.OFF, setpoint_c=23))

    def test_off_행동은_설정_온도_없이_통과한다(self):
        RuleCondition.model_validate(_condition(action=RuleAction.OFF, setpoint_c=None))

    def test_설정_온도_경계는_통과한다(self):
        RuleCondition.model_validate(_condition(setpoint_c=MIN_RULE_SETPOINT_C))
        RuleCondition.model_validate(_condition(setpoint_c=MAX_RULE_SETPOINT_C))

    def test_설정_온도_경계_밖은_거절한다(self):
        with pytest.raises(ValidationError):
            RuleCondition.model_validate(_condition(setpoint_c=MIN_RULE_SETPOINT_C - 1))
        with pytest.raises(ValidationError):
            RuleCondition.model_validate(_condition(setpoint_c=MAX_RULE_SETPOINT_C + 1))

    def test_id는_비면_안_된다(self):
        with pytest.raises(ValidationError):
            RuleCondition.model_validate(_condition(id=""))

    def test_모르는_키는_거절한다(self):
        with pytest.raises(ValidationError):
            RuleCondition.model_validate({**_condition(), "priority": 1})

    def test_threshold_c는_정수여야_한다(self):
        # ⭐ DB CHECK 가 못 잡는 셋 중 하나(실측, 정본 문서 §3) — 필드 타입 `int` 하나가
        # pydantic lax 모드에서 소수부 있는 float 를 스스로 거절한다.
        with pytest.raises(ValidationError):
            RuleCondition.model_validate(_condition(threshold_c=25.5))

    def test_threshold_c가_정수_모양의_float면_통과한다(self):
        # 25.0 은 정수와 값이 같아 pydantic lax 모드가 받아들인다 — 소수부가 있을 때만 거절.
        condition = RuleCondition.model_validate(_condition(threshold_c=25.0))
        assert condition.threshold_c == 25

    def test_조건_키_누락은_거절한다(self):
        # ⭐ DB CHECK 가 못 잡는 셋 중 하나 — `threshold_c` 가 아예 없는 조건.
        broken = _condition()
        del broken["threshold_c"]
        with pytest.raises(ValidationError):
            RuleCondition.model_validate(broken)


class TestZoneScheduleRuleShape:
    def test_조건_하나는_통과한다(self):
        ZoneScheduleRule.model_validate({"rules": [_condition()]})

    def test_상한_하한_짝은_통과한다(self):
        ZoneScheduleRule.model_validate(
            {
                "rules": [
                    _condition(
                        id="high-temp", comparison=RuleComparison.AT_LEAST, threshold_c=25, setpoint_c=23
                    ),
                    _condition(
                        id="low-temp",
                        comparison=RuleComparison.AT_MOST,
                        threshold_c=22,
                        action=RuleAction.OFF,
                        setpoint_c=None,
                    ),
                ]
            }
        )

    def test_빈_배열은_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneScheduleRule.model_validate({"rules": []})

    def test_조건_셋은_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneScheduleRule.model_validate(
                {
                    "rules": [
                        _condition(id="a", comparison=RuleComparison.AT_LEAST, threshold_c=25),
                        _condition(id="b", comparison=RuleComparison.AT_MOST, threshold_c=22),
                        _condition(id="c", comparison=RuleComparison.AT_LEAST, threshold_c=27),
                    ]
                }
            )

    def test_AT_LEAST가_둘이면_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneScheduleRule.model_validate(
                {
                    "rules": [
                        _condition(id="a", comparison=RuleComparison.AT_LEAST, threshold_c=25),
                        _condition(id="b", comparison=RuleComparison.AT_LEAST, threshold_c=27),
                    ]
                }
            )

    def test_AT_MOST가_둘이면_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneScheduleRule.model_validate(
                {
                    "rules": [
                        _condition(id="a", comparison=RuleComparison.AT_MOST, threshold_c=22),
                        _condition(id="b", comparison=RuleComparison.AT_MOST, threshold_c=20),
                    ]
                }
            )

    def test_하한이_상한_이상으로_역전되면_거절한다(self):
        # ⭐ DB CHECK 가 못 잡는 셋 중 하나(실측, 정본 문서 §3) — AT_MOST.threshold_c 가
        # AT_LEAST.threshold_c 보다 낮아야 하는데 여기선 같거나 높다.
        with pytest.raises(ValidationError):
            ZoneScheduleRule.model_validate(
                {
                    "rules": [
                        _condition(id="high-temp", comparison=RuleComparison.AT_LEAST, threshold_c=22),
                        _condition(id="low-temp", comparison=RuleComparison.AT_MOST, threshold_c=25),
                    ]
                }
            )

    def test_하한이_상한과_같아도_역전으로_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneScheduleRule.model_validate(
                {
                    "rules": [
                        _condition(id="high-temp", comparison=RuleComparison.AT_LEAST, threshold_c=25),
                        _condition(id="low-temp", comparison=RuleComparison.AT_MOST, threshold_c=25),
                    ]
                }
            )

    def test_id가_중복되면_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneScheduleRule.model_validate(
                {
                    "rules": [
                        _condition(id="same", comparison=RuleComparison.AT_LEAST, threshold_c=25),
                        _condition(id="same", comparison=RuleComparison.AT_MOST, threshold_c=22),
                    ]
                }
            )

    def test_모르는_최상위_키는_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneScheduleRule.model_validate({"rules": [_condition()], "priority": 1})

    def test_rules가_배열이_아니면_거절한다(self):
        with pytest.raises(ValidationError):
            ZoneScheduleRule.model_validate({"rules": {"id": "a"}})

    def test_frozen이라_대입이_막힌다(self):
        rule = ZoneScheduleRule.model_validate({"rules": [_condition()]})
        with pytest.raises(ValidationError):
            rule.rules = []
