"""규칙 기반 자동제어 v1 도메인 모델.

스펙: docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md
- StorePhase: 매장 단위 시간대 (PRE_OPEN/OPEN/PRE_CLOSE/CLOSED)
- ZoneFsmMode: OPEN 존 FSM 상태 (HOLD/BOOST/ECO)
- KitchenFsmPhase: CLOSED 주방 FSM 상태 (IDLE/COOLING/VENTING)
- DesiredCommand: 존 1개에 보낼 IR 절대 상태 (멱등 — toggle 금지)
- ZoneObservation: 센서 관측 1건 (fresh 2회 판정의 단위)
- StoreRuleControlState: rule_control_state.state jsonb에 저장되는 전체 상태
"""
from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import AliasChoices, BaseModel, Field, model_validator


class StorePhase(str, Enum):
    PRE_OPEN = "PRE_OPEN"
    OPEN = "OPEN"
    PRE_CLOSE = "PRE_CLOSE"
    CLOSED = "CLOSED"


class ZoneFsmMode(str, Enum):
    HOLD = "HOLD"    # COOL(M)/AUTO — 기본
    BOOST = "BOOST"  # COOL(L)/AUTO — 당기기
    ECO = "ECO"      # COOL(H)/AUTO — 절감


class KitchenFsmPhase(str, Enum):
    IDLE = "IDLE"
    COOLING = "COOLING"    # COOL(kitchen_target)/HIGH
    VENTING = "VENTING"    # FAN/AUTO — 증발기 코일 건조


class DesiredCommand(BaseModel):
    """존 1개의 IR 절대 상태. 동일성 비교로 재발행 중복 제거에 사용."""

    model_config = {"frozen": True}

    power: bool
    mode: Optional[str] = None   # COOL | FAN (v1은 DRY/HEAT 미사용)
    temp: Optional[int] = None   # 16~30 정수 (IR 격자)
    fan: Optional[str] = None    # AUTO | LOW | MEDIUM | HIGH

    @model_validator(mode="after")
    def validate_off_carries_nothing(self) -> "DesiredCommand":
        if not self.power and (self.mode is not None or self.temp is not None):
            raise ValueError("power=False 명령은 mode/temp를 갖지 않는다 (OFF는 OFF뿐)")
        return self


class ZoneObservation(BaseModel):
    """센서 관측 1건. measured_at은 timezone-aware 필수."""

    temperature: Optional[float] = None
    humidity: Optional[float] = None
    measured_at: datetime

    @model_validator(mode="after")
    def validate_tz_aware(self) -> "ZoneObservation":
        if self.measured_at.tzinfo is None:
            raise ValueError("measured_at must be timezone-aware")
        return self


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


class KitchenControlState(BaseModel):
    phase: KitchenFsmPhase = KitchenFsmPhase.IDLE
    venting_until: Optional[datetime] = None
    # COOLING 중 fresh→stale로 감시가 정지됐는가 (H 해제 1회 후 복구 대기)
    stale_halted: bool = False


class StoreRuleControlState(BaseModel):
    """rule_control_state.state jsonb 전체. 매장 1행."""

    schema_version: int = 1
    phase: Optional[StorePhase] = None
    zones: dict[str, ZoneControlState] = Field(default_factory=dict)  # key = aircon_id(str)
    kitchen: KitchenControlState = Field(default_factory=KitchenControlState)
    # 직전 틱의 오버라이드 지문 — 변경 감지 시 phase 엣지처럼 즉시 반영 (interval 우회)
    override_key: Optional[str] = None
