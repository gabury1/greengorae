"""규칙 기반 자동제어 v1 — ZoneObservation.

목적: 자동제어 유스케이스가 다루는 '상태'와 '명령'을 프레임워크 독립적으로 정의한다.
핵심 책임: 센서 관측 1건을 값객체로 표현하고 무결성 규칙을 검증(ZoneObservation).
주요 협력자: pydantic(값검증 전용). 이 모델은 도메인 서비스(decide 류)의 입력·출력이자
outbound 어댑터가 jsonb로 직렬화/역직렬화하는 대상이지만, 그들을 직접 알지 못한다(단방향).

스펙: docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md
- ZoneObservation: 센서 관측 1건 (fresh 2회 판정의 단위)
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, model_validator


class ZoneObservation(BaseModel):
    """센서 관측 1건. measured_at은 timezone-aware 필수."""

    temperature: Optional[float] = None
    humidity: Optional[float] = None
    measured_at: datetime

    @model_validator(mode="after")
    def validate_tz_aware(self) -> "ZoneObservation":
        # tz-naive 시각은 fresh/stale 경과시간 계산을 어긋나게 하므로 입구에서 차단.
        if self.measured_at.tzinfo is None:
            raise ValueError("measured_at must be timezone-aware")
        return self
