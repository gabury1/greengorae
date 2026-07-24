"""규칙 기반 자동제어 v1 — StorePhase.

목적: 자동제어 유스케이스가 다루는 '상태'와 '명령'을 프레임워크 독립적으로 정의한다.
핵심 책임: 시간대 상태를 값으로 고정(StorePhase).
주요 협력자: 이 모델은 도메인 서비스(decide 류)의 입력·출력이자
outbound 어댑터가 jsonb로 직렬화/역직렬화하는 대상이지만, 그들을 직접 알지 못한다(단방향).

스펙: docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md
- StorePhase: 매장 단위 시간대 (PRE_OPEN/OPEN/PRE_CLOSE/CLOSED)
"""

from enum import Enum


class StorePhase(str, Enum):
    PRE_OPEN = "PRE_OPEN"
    OPEN = "OPEN"
    PRE_CLOSE = "PRE_CLOSE"
    CLOSED = "CLOSED"
