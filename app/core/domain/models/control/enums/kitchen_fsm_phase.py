"""규칙 기반 자동제어 v1 — KitchenFsmPhase.

목적: 자동제어 유스케이스가 다루는 '상태'와 '명령'을 프레임워크 독립적으로 정의한다.
핵심 책임: 주방 FSM 상태를 값으로 고정(KitchenFsmPhase).
주요 협력자: 이 모델은 도메인 서비스(decide 류)의 입력·출력이자
outbound 어댑터가 jsonb로 직렬화/역직렬화하는 대상이지만, 그들을 직접 알지 못한다(단방향).

스펙: docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md
- KitchenFsmPhase: CLOSED 주방 FSM 상태 (IDLE/COOLING/VENTING)
"""

from enum import Enum


class KitchenFsmPhase(str, Enum):
    IDLE = "IDLE"
    COOLING = "COOLING"  # COOL(kitchen_target)/HIGH
    VENTING = "VENTING"  # FAN/AUTO — 증발기 코일 건조
