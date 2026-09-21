"""domain · Vo — `RULE` 전환점이 싣는 조건 목록.

*"실온이 N도 이상·이하면 이렇게"* 를 한둘 담는다. 순수 룰 베이스라 서버는 아무것도
계산하지 않고 사람이 적은 값을 그대로 따른다(정본 문서 §1). 판정(발사기)은
`ZoneScheduleRuleJudgementService`·`DispatchZoneScheduleUsecase`(S4)가 지고, 이 파일은 **저장할 모양과
값 규칙**만 진다.

- **조건은 1~2개, `AT_LEAST` 최대 1개·`AT_MOST` 최대 1개다**(정본 문서 §3). 셋 이상을
  허용하면 겹침이 필연이다 — 조건이 범위가 아니라 한쪽 부등호라서다. 그래서 상한 하나 +
  하한 하나까지로 막는다. 둘 다 있으면 `AT_MOST.threshold_c < AT_LEAST.threshold_c` 다 —
  안 그러면 상한이 하한보다 낮아 두 조건이 겹치거나 뒤집힌다.
- **불변이다**(`frozen=True`). 규칙은 늘 통째로 다시 쓴다(정본 문서 §2 — "UPDATE 는 바뀐
  뒤 상태를 통째로 싣는다") — 조건 하나만 고치는 편집이 없으므로 대입으로 고칠 이유가
  없고, 굳이 열면 `ZoneSchedule` 이 진 대입 위험(그 모듈 docstring)을 여기도 떠안는다.
- **모르는 키를 막는다**(`extra="forbid"`) — DB CHECK(`ck_zone_schedules_rule_shape`)가
  최상위 키를 `rules` 하나로 강제하는 것과 짝이다. 도메인이 더 느슨하면 API 로 들어온
  값이 여기는 통과하고 DB 에서만 막혀, 거절이 400 대신 무번역 500 이 된다.
- **`threshold_c` 는 `int` 타입 하나로 소수부 있는 값을 거절한다.** pydantic lax 모드는
  `int` 필드에 `"25"` 같은 정수 모양 문자열이나 `25.0` 같은 정수 모양 float 는 그대로
  받아들이고, `25.5` 처럼 **소수부가 있는 값만** 거절한다 — "정수 타입을 강제한다" 가
  아니라 "소수부를 거절한다" 가 정확한 표현이다. 별도 검증자 없이 DB CHECK 가 못 잡는
  구멍(실측, 정본 문서 §3) 하나를 이 필드 타입이 도메인에서 막는다.
- **온도 상수(`MIN/MAX_RULE_SETPOINT_C`)의 정본이 이 파일이다** — `schedule.py` 가 이미
  이 파일의 `ZoneScheduleRule` 을 필드로 물고 있어서(`schedule.py` → `values/rule.py`),
  방향을 뒤집어 이 파일이 상수를 소유하고 `schedule.py` 가 그것을 가져와 자신의
  `MIN/MAX_SETPOINT_C` 로 다시 노출해도 순환이 생기지 않는다(정정, 2026-09-21 —
  이전 버전은 "순환이 불가피하다" 고 적었는데 실제로는 이미 있는 단방향 의존을 그대로
  타면 될 일이었다). 사장님이 고르는 온도의 상식 범위라는 같은 개념을 상수 하나가
  진다 — `schedule.py` 의 값은 이 파일 값의 별칭이지 별도 리터럴이 아니다.
"""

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
