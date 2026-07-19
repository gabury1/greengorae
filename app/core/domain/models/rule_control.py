#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model   [폴더: domain/models]
# 왜 이 레이어인가: 규칙 기반 자동제어의 순수 상태/값객체를 정의만 한다.
#   StorePhase·ZoneFsmMode 등 값 열거, DesiredCommand 같은 불변 IR 명령,
#   jsonb에 직렬화될 매장 전체 상태(StoreRuleControlState)를 표현한다.
#   시간대·제어·프레임워크를 갈아끼워도 안 바뀌는 사업 개념의 핵이라 도메인 모델이다.
#   DB/MQTT/HTTP를 부르는 코드가 전혀 없고 계약(unwrap/publish)도 정의하지 않는다.
# 의존 규칙: domain은 아무것도 import 안 한다(안쪽 최심부). 바깥이 나를 import할 뿐.
# 경계 점검: ✅ import는 표준 라이브러리(datetime/enum/typing)와 pydantic뿐 —
#   인프라(sqlalchemy/mqtt/fastapi)·ports·application을 전혀 참조하지 않는다.
#   pydantic은 순수 데이터 검증 라이브러리(I/O 없음)라 도메인 값객체 정의 용도로 허용 범위.
#   validator들도 순수 판정(부작용 없음)이라 도메인 규칙의 결에 맞는다.
#═══════════════════════════════════════════════════════
"""규칙 기반 자동제어 v1 도메인 모델.

목적: 자동제어 유스케이스가 다루는 '상태'와 '명령'을 프레임워크 독립적으로 정의한다.
핵심 책임:
- 시간대/FSM 상태를 값으로 고정(StorePhase, ZoneFsmMode, KitchenFsmPhase).
- 존에 내릴 IR 절대 상태를 불변 값객체로 표현하고 무결성 규칙을 검증(DesiredCommand).
- rule_control_state.state jsonb에 통째로 실릴 매장 상태 트리를 표현(StoreRuleControlState).
주요 협력자: pydantic(값검증 전용). 이 모델은 도메인 서비스(decide 류)의 입력·출력이자
outbound 어댑터가 jsonb로 직렬화/역직렬화하는 대상이지만, 그들을 직접 알지 못한다(단방향).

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

    # frozen: 값객체로서 불변 — 동일성(==) 비교가 안정적이어야 재발행 중복 제거가 성립.
    model_config = {"frozen": True}

    power: bool
    mode: Optional[str] = None   # COOL | FAN (v1은 DRY/HEAT 미사용)
    temp: Optional[int] = None   # 16~30 정수 (IR 격자)
    fan: Optional[str] = None    # AUTO | LOW | MEDIUM | HIGH

    @model_validator(mode="after")
    def validate_off_carries_nothing(self) -> "DesiredCommand":
        # OFF는 OFF뿐 — mode/temp를 실은 OFF는 동일성 비교를 흐트려 멱등성을 깬다.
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
        # tz-naive 시각은 fresh/stale 경과시간 계산을 어긋나게 하므로 입구에서 차단.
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
