"""domain/services/zone — 규칙 조건 판정의 경계 테스트(S4 C2).

발사기(S4 C4)와 존 목록(S4 C5)이 이 판정 하나를 함께 쓴다. 여기서 못박는 것은 다섯이다.

1. **온도를 모르면 `NO_READING`** — 조건을 보기도 전에 갈린다.
2. **상한(`AT_LEAST`)이 실온 이상일 때 걸린다.**
3. **하한(`AT_MOST`)이 실온 이하일 때 걸린다.**
4. **어느 조건에도 안 걸리면 `IDLE`** — `rule_id`·`setpoint_c` 는 `None`(직전 결정 유지,
   정본 문서 동작 원칙 2).
5. **`action=OFF` 조건이 걸리면 `FIRED` 이지만 `setpoint_c` 는 `None`.**
"""

from app.core.domain.models.zone.enums.rule_action import RuleAction
from app.core.domain.models.zone.enums.rule_comparison import RuleComparison
from app.core.domain.models.zone.values.rule import RuleCondition, ZoneScheduleRule
from app.core.domain.models.zone.values.rule_judgement import RuleJudgement, RuleJudgementState
from app.core.domain.services.zone.rule_judgement_service import RuleJudgementService

HIGH = RuleCondition(
    id="high-temp",
    comparison=RuleComparison.AT_LEAST,
    threshold_c=25,
    action=RuleAction.SETPOINT,
    setpoint_c=23,
)
LOW = RuleCondition(
    id="low-temp",
    comparison=RuleComparison.AT_MOST,
    threshold_c=22,
    action=RuleAction.SETPOINT,
    setpoint_c=26,
)
LOW_OFF = RuleCondition(
    id="low-off", comparison=RuleComparison.AT_MOST, threshold_c=22, action=RuleAction.OFF
)


def _rule(*conditions: RuleCondition) -> ZoneScheduleRule:
    return ZoneScheduleRule(rules=list(conditions))


def test_온도를_모르면_NO_READING이다():
    service = RuleJudgementService()

    result = service.judge(_rule(HIGH, LOW), None)

    assert result == RuleJudgement(state=RuleJudgementState.NO_READING)


def test_상한_이상이면_그_조건이_걸린다():
    service = RuleJudgementService()

    result = service.judge(_rule(HIGH, LOW), 25.0)

    assert result == RuleJudgement(state=RuleJudgementState.FIRED, rule_id="high-temp", setpoint_c=23)


def test_상한보다_높아도_걸린다():
    service = RuleJudgementService()

    result = service.judge(_rule(HIGH, LOW), 29.0)

    assert result.state is RuleJudgementState.FIRED
    assert result.rule_id == "high-temp"


def test_하한_이하이면_그_조건이_걸린다():
    service = RuleJudgementService()

    result = service.judge(_rule(HIGH, LOW), 22.0)

    assert result == RuleJudgement(state=RuleJudgementState.FIRED, rule_id="low-temp", setpoint_c=26)


def test_사이면_IDLE이고_아무것도_안_싣는다():
    service = RuleJudgementService()

    result = service.judge(_rule(HIGH, LOW), 23.5)

    assert result == RuleJudgement(state=RuleJudgementState.IDLE)


def test_경계값_바로_안쪽은_IDLE이다():
    """24.9 는 25 미만이라 상한이 안 걸리고, 22.1 은 22 초과라 하한도 안 걸린다."""
    service = RuleJudgementService()

    assert service.judge(_rule(HIGH, LOW), 24.9).state is RuleJudgementState.IDLE
    assert service.judge(_rule(HIGH, LOW), 22.1).state is RuleJudgementState.IDLE


def test_OFF_조건이_걸리면_FIRED이지만_setpoint_c는_없다():
    service = RuleJudgementService()

    result = service.judge(_rule(LOW_OFF), 20.0)

    assert result == RuleJudgement(state=RuleJudgementState.FIRED, rule_id="low-off", setpoint_c=None)


def test_조건이_하나뿐이어도_걸리지_않으면_IDLE이다():
    service = RuleJudgementService()

    result = service.judge(_rule(HIGH), 20.0)

    assert result == RuleJudgement(state=RuleJudgementState.IDLE)
