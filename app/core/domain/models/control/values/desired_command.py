"""규칙 기반 자동제어 v1 — DesiredCommand.

목적: 자동제어 유스케이스가 다루는 '상태'와 '명령'을 프레임워크 독립적으로 정의한다.
핵심 책임: 존에 내릴 IR 절대 상태를 불변 값객체로 표현하고 무결성 규칙을 검증(DesiredCommand).
주요 협력자: pydantic(값검증 전용). 이 모델은 도메인 서비스(decide 류)의 입력·출력이자
outbound 어댑터가 jsonb로 직렬화/역직렬화하는 대상이지만, 그들을 직접 알지 못한다(단방향).

스펙: docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md
- DesiredCommand: 존 1개에 보낼 IR 절대 상태 (멱등 — toggle 금지)
"""

from typing import Optional

from pydantic import BaseModel, model_validator


class DesiredCommand(BaseModel):
    """존 1개의 IR 절대 상태. 동일성 비교로 재발행 중복 제거에 사용."""

    # frozen: 값객체로서 불변 — 동일성(==) 비교가 안정적이어야 재발행 중복 제거가 성립.
    model_config = {"frozen": True}

    power: bool
    mode: Optional[str] = None  # COOL | FAN (v1은 DRY/HEAT 미사용)
    temp: Optional[int] = None  # 16~30 정수 (IR 격자)
    fan: Optional[str] = None  # AUTO | LOW | MEDIUM | HIGH

    @model_validator(mode="after")
    def validate_off_carries_nothing(self) -> "DesiredCommand":
        # OFF는 OFF뿐 — mode/temp를 실은 OFF는 동일성 비교를 흐트려 멱등성을 깬다.
        if not self.power and (self.mode is not None or self.temp is not None):
            raise ValueError("power=False 명령은 mode/temp를 갖지 않는다 (OFF는 OFF뿐)")
        return self
