"""domain/models/zone/values — `ZoneScheduleRule`·`RuleCondition` 값 규칙 테스트(S3).

정본 문서(`시간표 규칙 스키마·API.md`) §3 "검증" 표의 여덟 가지와, 그중 **DB CHECK 가
못 잡는 것**을 여기서 반드시 잡는다.

⚠️ **그 수는 "셋" 이 아니다(S5 검수 4번 정정, 2026-09-21 재실측).** 정본 문서 §3 하단
표가 센 셋(`threshold_c` 소수 · 하한(AT_MOST)이 상한(AT_LEAST) 이상으로 역전 · 조건 키
누락)에 더해, 실제로 DB CHECK 를 통과하는 것이 여덟 더 있다 — `AT_LEAST` 둘 ·
`AT_MOST` 둘 · `id` 빈 문자열 · `id` 중복 · 조건 안의 모르는 키 · `setpoint_c` 소수 ·
`id` 가 문자열이 아님 · `rules[0]` 이 객체가 아님. 합쳐서 **열하나**다 — 셋만 재고
멈추면 이 여덟은 "DB 가 막겠지" 라는 근거 없는 믿음 아래 무방비로 남는다. 아래
클래스들에 흩어진 테스트 전부가 합쳐 이 열하나를 잡는다(이름에 "DB CHECK 가 못
잡는" 주석이 달린 것들 + `setpoint_c` 소수 · `id` 문자열 여부 · `rules` 원소 타입).
DB 쪽 매트릭스(CHECK 가 실제로 잡는 나머지)는
`tests/integration/test_zone_schedules_migration_db.py` 가 잰다 — 그 파일의
`test_rule_shape_lets_the_eleven_domain_only_cases_through` 가 이 열하나를 DB 축에서
거울로 잰다(같은 수, 같은 목록).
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

    def test_setpoint_c는_정수여야_한다(self):
        # S5 검수 4번 — DB CHECK 의 `setpoint_c` 절(`@.setpoint_c.type() == "number" &&
        # (@.setpoint_c < 18 || @.setpoint_c > 30)`)은 범위만 재지 정수 여부는 안 잰다.
        # `23.5` 는 18~30 안이라 그대로 통과한다(실측) — `threshold_c` 와 같은 구멍이
        # `setpoint_c` 에도 있는데 정본 문서의 "셋" 목록에는 없었다. `int` 필드 타입
        # 하나가 도메인에서 이 구멍을 막는다.
        with pytest.raises(ValidationError):
            RuleCondition.model_validate(_condition(setpoint_c=23.5))

    def test_id가_문자열이_아니면_거절한다(self):
        # S5 검수 4번 — DB CHECK 는 `id` 의 타입을 아예 안 잰다(어떤 jsonpath 절도 `id` 를
        # 안 본다). 정수 `id` 도 그대로 통과한다(실측). `id: str` 필드 타입이 도메인에서
        # 이 구멍을 막는다.
        with pytest.raises(ValidationError):
            RuleCondition.model_validate({**_condition(), "id": 5})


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
        """⚠️ (정정, S5 검수 6번) 이 이름이 재는 것은 `rules` 의 `max_length=2` **필드
        제약이 아니다.** `comparison` 이 `AT_LEAST`·`AT_MOST` 둘뿐이라 조건 3개는
        비둘기집 원리로 항상 어느 한쪽이 둘 이상 겹치고, 그것을 `validate_rules` 의
        "각 최대 1개" 검증자가 먼저 잡는다 — 아래 배치(AT_LEAST 둘 + AT_MOST 하나)가
        바로 그 겹침이다. `max_length=2` 필드 제약 자체를 지워도 이 테스트는 초록
        그대로다(실측). 길이 제약의 정본 근거는 `ZoneScheduleRule.rules` 필드 옆 NOTE.
        """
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

    def test_rules의_원소가_객체가_아니면_거절한다(self):
        # S5 검수 4번 — `rules` 자체는 배열이라 DB CHECK 의 `jsonb_typeof(rule->'rules') =
        # 'array'` · 길이 절을 그대로 통과한다(실측, `rules: [1, 2]`). 원소 각각이 조건
        # 객체인지는 `list[RuleCondition]` 원소 타입이 도메인에서 막는다.
        with pytest.raises(ValidationError):
            ZoneScheduleRule.model_validate({"rules": [1, 2]})

    def test_frozen이라_대입이_막힌다(self):
        rule = ZoneScheduleRule.model_validate({"rules": [_condition()]})
        with pytest.raises(ValidationError):
            rule.rules = []
