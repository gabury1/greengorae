"""규칙 기반 자동제어 v1 — ZoneControlState.

목적: 자동제어 유스케이스가 다루는 '상태'와 '명령'을 프레임워크 독립적으로 정의한다.
핵심 책임: 존 FSM 제어 상태를 값객체로 표현(ZoneControlState).
주요 협력자: pydantic(값검증 전용). 이 모델은 도메인 서비스(decide 류)의 입력·출력이자
outbound 어댑터가 jsonb로 직렬화/역직렬화하는 대상이지만, 그들을 직접 알지 못한다(단방향).

스펙: docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md
- ZoneControlState: 존 FSM의 현재 제어 상태
"""

from datetime import datetime
from typing import Optional

from pydantic import AliasChoices, BaseModel, Field

from app.core.domain.models.control.enums.zone_fsm_mode import ZoneFsmMode
from app.core.domain.models.control.values.desired_command import DesiredCommand


class ZoneControlState(BaseModel):
    """에어컨 1대(존)의 지속 상태."""

    fsm: ZoneFsmMode = ZoneFsmMode.HOLD
    desired: Optional[DesiredCommand] = None
    # 마지막 MQTT publish 성공 시각 — 30분 재단언 타이머 기준.
    # ★정직한 의미: 허브 ACK도 에어컨 수신도 보장하지 않는다 (단방향 IR 한계, 스펙 §7).
    #   실제 ACK 루프(pending_cmd_id + process_ack + timeout retry)는 v2.
    # validation_alias: 구 필드명(last_acked_at)으로 저장된 기존 jsonb 상태 호환.
    last_publish_at: Optional[datetime] = Field(
        default=None,
        validation_alias=AliasChoices("last_publish_at", "last_acked_at"),
    )
    # PRE_OPEN에서 L→M 완화가 발생했는가 (완화 후 L 복귀 금지)
    pre_open_relaxed: bool = False
    # stale fail-safe로 자동제어가 정지된 존인가 (fresh 2회 복구 시 해제)
    stale_halted: bool = False
