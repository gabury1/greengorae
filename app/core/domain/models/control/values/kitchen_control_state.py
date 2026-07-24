"""규칙 기반 자동제어 v1 — KitchenControlState.

목적: 자동제어 유스케이스가 다루는 '상태'와 '명령'을 프레임워크 독립적으로 정의한다.
핵심 책임: 주방 FSM 제어 상태를 값객체로 표현(KitchenControlState).
주요 협력자: pydantic(값검증 전용). 이 모델은 도메인 서비스(decide 류)의 입력·출력이자
outbound 어댑터가 jsonb로 직렬화/역직렬화하는 대상이지만, 그들을 직접 알지 못한다(단방향).

스펙: docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md
- KitchenControlState: 주방 FSM의 현재 제어 상태
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from app.core.domain.models.control.enums.kitchen_fsm_phase import KitchenFsmPhase


class KitchenControlState(BaseModel):
    phase: KitchenFsmPhase = KitchenFsmPhase.IDLE
    venting_until: Optional[datetime] = None
    # COOLING 중 fresh→stale로 감시가 정지됐는가 (H 해제 1회 후 복구 대기)
    stale_halted: bool = False
