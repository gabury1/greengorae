"""domain · Vo — `ZoneScheduleRuleJudgementService.judge` 가 내는 판정 결과(S4).

발사기와 존 목록이 이 값을 함께 쓴다(정본 문서 §2 #3·§4) — 판정을 낸 도메인 서비스
아래에 둘 자리가 없어(레이어 바닥) 여기로 올라온다(`부품 카탈로그` §3의 "업무가 부르는
개념인가" 판정 — 이 값은 업무 개념이지 usecase 전용 모양이 아니다).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.zone.enums.rule_judgement_state import RuleJudgementState


class RuleJudgement(BaseModel):
    """규칙 판정 결과 한 건 — 식별자가 없는 값이라 Vo 다.

    `state` 는 늘 실린다. `rule_id`·`setpoint_c` 는 `state=FIRED` 일 때만 뜻이 있다 —
    `IDLE`·`NO_READING` 이면 둘 다 `None` 이다(정본 문서 §2 #3의 표).
    """

    model_config = ConfigDict(frozen=True)

    state: RuleJudgementState
    # 걸린 조건의 `id`. `FIRED` 가 아니면 `None`.
    rule_id: str | None = None
    # 걸린 조건이 낼 설정 온도. `FIRED` 이고 `action=SETPOINT` 면 값이 있고, `action=OFF`
    # 면 `FIRED` 여도 `None` 이다(끄기는 온도가 없다) — `IDLE`·`NO_READING` 도 `None` 이다.
    setpoint_c: int | None = None
