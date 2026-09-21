"""domain · Service — `RULE` 전환점의 조건을 지금 실온에 맞춰 판정한다."""

from app.core.domain.models.zone.enums.rule_action import RuleAction
from app.core.domain.models.zone.enums.rule_comparison import RuleComparison
from app.core.domain.models.zone.enums.rule_judgement_state import RuleJudgementState
from app.core.domain.models.zone.values.rule import ZoneScheduleRule
from app.core.domain.models.zone.values.rule_judgement import RuleJudgement


class ZoneScheduleRuleJudgementService:
    """규칙 조건 목록을 지금 실온 하나에 맞춰 `FIRED`·`IDLE`·`NO_READING` 으로 가른다.

    발사기(`DispatchZoneScheduleUsecase`)와 존 목록(`ListZonesUsecase`)이 이 하나를
    함께 쓴다 — 두 벌이 되면 화면과 실제가 갈린다(정본 문서 §4).
    """

    def judge(self, rule: ZoneScheduleRule, temperature_c: float | None) -> RuleJudgement:
        """조건 목록을 실온 하나에 맞춰 판정한다.

        경계는 `AT_LEAST` 가 이상, `AT_MOST` 가 이하다. 저장 단계가 이미 상한이 하한보다
        낮은 입력을 막으므로(`ZoneScheduleRule.validate_rules`) 실온이 두 조건에 동시에
        걸리는 입력은 존재하지 않는다 — 그래서 걸린 조건 하나를 찾으면 그것이 곧 답이고
        우선순위를 가릴 필요가 없다.

        Args:
            rule: 판정할 조건 목록(`RULE` 전환점의 `rule`).
            temperature_c: 지금 실온. 잴 값이 없으면 `None` 이다.
        Returns:
            `NO_READING`(온도를 모른다) · `IDLE`(어느 조건에도 안 걸렸다) ·
            `FIRED`(걸린 조건의 `id` 와 그 조건이 낼 설정 온도 — `action=OFF` 면
            `setpoint_c` 는 `None`).
        """
        if temperature_c is None:
            return RuleJudgement(state=RuleJudgementState.NO_READING)
        for condition in rule.rules:
            if self._hits(condition.comparison, condition.threshold_c, temperature_c):
                return RuleJudgement(
                    state=RuleJudgementState.FIRED,
                    rule_id=condition.id,
                    setpoint_c=condition.setpoint_c if condition.action is RuleAction.SETPOINT else None,
                )
        return RuleJudgement(state=RuleJudgementState.IDLE)

    @staticmethod
    def _hits(comparison: RuleComparison, threshold_c: int, temperature_c: float) -> bool:
        """조건 하나가 지금 실온에 걸리는가."""
        if comparison is RuleComparison.AT_LEAST:
            return temperature_c >= threshold_c
        return temperature_c <= threshold_c
