"""domain · Vo — `RULE` 전환점이 싣는 조건 목록."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.domain.models.zone.enums.rule_action import RuleAction
from app.core.domain.models.zone.enums.rule_comparison import RuleComparison

# 정본. `ZoneSchedule.MIN/MAX_SETPOINT_C` (사장님이 고르는 온도의 상식 범위, 같은 개념)는
# 이 값을 가져다 쓰는 별칭이다 — 모듈 docstring을 보라.
MIN_RULE_SETPOINT_C = 18
MAX_RULE_SETPOINT_C = 30

MIN_RULE_CONDITIONS = 1
MAX_RULE_CONDITIONS = 2


class RuleCondition(BaseModel):
    """조건 하나 — *"실온이 N 도 이상·이하면 이렇게"*.

    `id` 는 화면·로그·`rule_status.rule_id` 가 쓰는 이름이다. 서버는 이 값의 뜻을
    해석하지 않는다(정본 문서 §3) — 유일성만 `ZoneScheduleRule` 이 구간 안에서 잰다.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(min_length=1)
    comparison: RuleComparison
    threshold_c: int
    action: RuleAction
    # `action=SETPOINT` 일 때만 값이 있다 — `ZoneSchedule.setpoint_c` 와 같은 범위다(값이
    # 같은 이유는 모듈 docstring).
    setpoint_c: int | None = Field(default=None, ge=MIN_RULE_SETPOINT_C, le=MAX_RULE_SETPOINT_C)

    @model_validator(mode="after")
    def validate_action_setpoint(self) -> "RuleCondition":
        if self.action is RuleAction.SETPOINT and self.setpoint_c is None:
            raise ValueError(f"조건 '{self.id}': action=SETPOINT 이면 setpoint_c 가 있어야 합니다")
        if self.action is RuleAction.OFF and self.setpoint_c is not None:
            raise ValueError(f"조건 '{self.id}': action=OFF 면 setpoint_c 를 실을 수 없습니다")
        return self


class ZoneScheduleRule(BaseModel):
    """`RULE` 전환점이 싣는 조건 목록 — 상한 하나 + 하한 하나까지.

    저장 모양은 `{"rules": [...]}` 이다(정본 문서 §2·§3). 이 봉투가 곧 이 타입이라, 조회·
    저장·응답이 같은 모양을 그대로 오간다 — 앞뒤에서 다시 풀거나 감싸지 않는다.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    # NOTE (S5 검수 6번, 2026-09-21) `max_length=2` 를 지워도 오늘은 전량 초록이다 —
    # `comparison` 이 `AT_LEAST`·`AT_MOST` 단 둘뿐이라, 조건 3개는 비둘기집 원리로
    # 이미 `validate_rules` 의 "각 최대 1개" 가 잡는다(3개면 둘 중 하나가 반드시
    # 겹친다). 그래서 `tests/unit/test_zone_schedule_rule_value.py` 의
    # `test_조건_셋은_거절한다` 가 재는 것은 **이 길이 제약이 아니라 그 비둘기집
    # 원리**다 — 이름과 실제로 잡는 자리가 다르다. 이 필드를 지우라는 뜻이 아니다:
    # `comparison` 에 셋째 값이 늘어나는 날(예: 범위 비교) 비둘기집이 깨지고 이 길이
    # 제약이 유일한 방어선이 된다 — 그날을 위해 남겨 둔다.
    rules: list[RuleCondition] = Field(min_length=MIN_RULE_CONDITIONS, max_length=MAX_RULE_CONDITIONS)

    @model_validator(mode="after")
    def validate_rules(self) -> "ZoneScheduleRule":
        ids = [condition.id for condition in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("조건 id 는 구간 안에서 유일해야 합니다")

        at_least = [c for c in self.rules if c.comparison is RuleComparison.AT_LEAST]
        at_most = [c for c in self.rules if c.comparison is RuleComparison.AT_MOST]
        if len(at_least) > 1:
            raise ValueError("AT_LEAST 조건은 최대 1개입니다")
        if len(at_most) > 1:
            raise ValueError("AT_MOST 조건은 최대 1개입니다")
        if at_least and at_most and at_most[0].threshold_c >= at_least[0].threshold_c:
            raise ValueError(
                "AT_MOST.threshold_c 는 AT_LEAST.threshold_c 보다 작아야 합니다"
                f" (AT_MOST={at_most[0].threshold_c}, AT_LEAST={at_least[0].threshold_c})"
            )
        return self
