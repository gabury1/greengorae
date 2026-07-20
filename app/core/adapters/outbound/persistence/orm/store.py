"""`stores`/`control_policies`/`comfort_feedback`/`dashboard_ac_control_requests`/
`control_decisions`/`device_commands`/`sensor_readings`/`runtime.sensor_reports`/
`runtime.command_logs` declarative 모델 (O6 — God repo `postgres_repo.py`의 CRUD
전용 슬라이스, §5-3 마지막 슬라이스).

근거: 07-ORM-전환-설계.md §4-3(declarative 모델 배치)·§6(postgres_repo.py 확정
잔존 10개 — `list_dashboard_store_summaries`/`get_dashboard_store_detail`/
`list_dashboard_command_logs`/`list_dashboard_sensor_reading_logs`/
`get_dashboard_savings_estimate_inputs`/`get_dashboard_manual_control_target`/
`list_mobile_recent_event_sources`/`get_mobile_home_snapshot`/
`list_mobile_home_zone_snapshots`/`get_store_zone_temperatures`는 raw `text()`
유지 — 이 파일이 매핑하는 엔티티는 그 10개 밖의 CRUD 메서드에서만 쓰인다).
손작성 마이그레이션(`migrations/versions/20260606_0001_mvp_schema.py`,
`20260606_0002_runtime_repository_tables.py`,
`20260703_0001_add_store_schedule_control_overrides.py`의 `stores.schedule`/
`stores.last_occupied` 추가분)의 컬럼·타입·nullable·server_default와 정확히
일치시킨다(R1 드리프트 방지).

## `Store`가 O6에서 처음 매핑되는 이유
§5-1: "store 전용 ORM 슬라이스는 없음(store CRUD는 O6 `postgres_repo`에 있음)".
O1(`work_order`)·O2(`control_override`)·O3(`dashboard_user`)·O4(`device`)는
모두 `stores`를 참조하면서도 `stores`가 미매핑이라 raw `text()` 락/조회로
혼용했다(각 파일 클래스 docstring 참조). 여기서 `Store`가 처음 매핑된다.

## `ControlDecision`도 이 슬라이스에서 함께 매핑되는 이유(이식본 확장)
원본 O6은 `control_decisions`를 매핑하지 않았다(당시 CRUD 소비자가 없고
postgres_repo의 read는 전부 확정 잔존 10개 안의 raw projection). 이 이식본은
auth 저장소(`postgres_auth_repository.py`)의 dev seed
(`_ensure_dev_mobile_test_data`)가 `control_decisions`에 upsert하므로 —
경량 `table()` 핸들 대신 정식 엔티티를 쓰도록 — `ControlDecision`을 여기서
함께 매핑한다. 타깃(stores/aircons/control_policies)이 같은 `Base.metadata`
안에서 해소되므로 FK도 그대로 붙인다.

## FK 정책 — 이 파일 안에서는 신규 매핑 테이블 연결, 기존 파일은 안 건드림
- `ControlPolicy.store_id`/`ComfortFeedback.store_id`/
  `DashboardAcControlRequest.store_id`/`ControlDecision.store_id` →
  `ForeignKey("stores.id")`: 같은 파일 안에서 `Store`가 함께 매핑되므로 즉시
  해소(§4-3 O1 원칙과 동일).
- `ControlPolicy.aircon_id`/`DashboardAcControlRequest.aircon_id`/
  `DeviceCommand.aircon_id`/`ControlDecision.aircon_id` → `ForeignKey("aircons.id")`,
  `DeviceCommand.node_id` → `ForeignKey("nodes.id")`, `DeviceCommand.hub_id`
  → `ForeignKey("hubs.id")`, `SensorReading.node_id` → `ForeignKey("nodes.id")`:
  `aircons`/`hubs`/`nodes`는 O4(`orm/device.py`)가 이미 매핑했고 같은
  `Base.metadata`를 공유한다 — O5의 `RefreshToken.member_id → members.id`(O3가
  먼저 매핑한 `members` 재사용)와 동일한 크로스파일 FK 패턴. **역방향으로
  `orm/device.py`의 `Aircon.store_id`/`Hub.store_id`에 FK를 소급 추가하지는
  않는다** — 이미 수렴한 O4 파일을 건드리는 건 이 슬라이스의 범위 밖이고(§3
  최소 변경 규율), DB 레벨 FK는 마이그레이션이 이미 보장하므로 정합성 손실이
  없다.
- `ControlPolicy.aircon_id`(재확인)/`ControlDecision.policy_id` →
  `ForeignKey("control_policies.id")`: `ControlPolicy`가 이 파일 안에서 함께
  매핑되므로 즉시 해소.
- `ComfortFeedback.member_id`/`DashboardAcControlRequest.member_id`/
  `DeviceCommand.member_id` → `ForeignKey("members.id")`: O3(`orm/dashboard_user.py`)가
  이미 매핑한 `members` 재사용(위와 동일 근거).
- `DeviceCommand.decision_id` → `ForeignKey("control_decisions.id")`: 원본 O6은
  `control_decisions` 미매핑이라 이 FK를 비워 뒀으나, 이 이식본이 위와 같이
  `ControlDecision`을 함께 매핑하므로 같은 metadata 안에서 타깃이 해소된다 —
  DB 레벨 FK(`fk_device_commands_decision_id_control_decisions`)를 ORM에도
  복원한다.

## JSONB 컬럼 (R6)
`Store.business_hours`/`Store.schedule`, `ControlPolicy.parameters`,
`DashboardAcControlRequest.payload`, `DeviceCommand.payload`,
`ControlDecision.reasoning`, `SensorReading.extra`는 전부 `postgresql.JSONB`로
명시 타입 선언한다(R6). 값 교체(전체 재할당, 예:
`update_mobile_business_hours`/`save_store_schedule`)는 컬럼 전체를 새 dict로
덮어써 dirty 추적이 자동으로 잡히므로 `MutableDict.as_mutable(...)`이 필요
없다. `mark_dashboard_device_command_sent`(구 `jsonb_set(...)` 부분갱신, R6가
지목한 라인)만 예외 — 기존 payload의 제자리(in-place) 딕셔너리 mutate가
아니라 여전히 **DB 표현식**(`func.jsonb_set`/`func.to_jsonb`)으로 남기되(§6
"raw by necessity"류 표현), `text()` 문자열이 아니라 ORM `update()` Core
구문으로 표현해 select()-only 규약(§4-1)을 지킨다 — repo 파일 docstring 참조.

## CHECK 제약/부분 UNIQUE 인덱스는 ORM에 안 옮긴다
`ck_stores_*`(없음)·`ck_control_policies_*`·`ck_comfort_feedback_feedback_type`·
`ck_control_decisions_*`·`ck_device_commands_*`·부분 UNIQUE
(`uq_control_policies_active_store_default` 등)는 DB가 이미 강제한다.
손작성 마이그레이션과의 2번째 진실원을 늘리지 않기 위해(§4-2 R1) 컬럼
타입/nullable/server_default만 미러링한다.

## `relationship()` 없음
이 파일이 매핑하는 어떤 엔티티도 `relationship()`을 선언하지 않는다(§6:
이 마이그레이션 전체에서 신규 `relationship()` 0).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, Numeric, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base

# 20260703_0001의 stores.schedule 기본값(JSONB) — 손작성 마이그레이션과
# 문자 그대로 lockstep(R1). 코드에서 이 값에 의존하지 않는다(create_store는
# schedule을 세팅하지 않고 DB server_default에 맡긴다) — 문서화 목적.
_STORE_SCHEDULE_SERVER_DEFAULT = (
    """'{"operating": {"hours": [], "special_days": [], "closed_on_holidays": false}, """
    """"temperature": {"default_c": 24.0, "peaks": []}}'::jsonb"""
)


class Store(Base):
    """`stores` 테이블 — 매장. O6에서 최초 매핑(위 모듈 docstring 참조)."""

    __tablename__ = "stores"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    address: Mapped[str] = mapped_column(Text)
    region: Mapped[str] = mapped_column(Text)
    store_type: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'ONBOARDING'"))
    floor_area_m2: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 2), default=None)
    aircon_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    business_hours: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, default=None)
    schedule: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text(_STORE_SCHEDULE_SERVER_DEFAULT)
    )
    last_occupied: Mapped[Optional[bool]] = mapped_column(Boolean, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ControlPolicy(Base):
    """`control_policies` 테이블 — 매장/에어컨별 제어 정책."""

    __tablename__ = "control_policies"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    aircon_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("aircons.id"), default=None)
    name: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(Text, server_default=text("'AUTO_CONTROL'"))
    status: Mapped[str] = mapped_column(Text, server_default=text("'ACTIVE'"))
    min_target_temp: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    max_target_temp: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    default_target_temp: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    temperature_deadband_c: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    min_command_interval_seconds: Mapped[int] = mapped_column(Integer)
    business_hours_only: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    parameters: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ComfortFeedback(Base):
    """`comfort_feedback` 테이블 — 손님 쾌적도 피드백(추워요/더워요/일시정지)."""

    __tablename__ = "comfort_feedback"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id"))
    feedback_type: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DashboardAcControlRequest(Base):
    """`dashboard_ac_control_requests` 테이블 — 대시보드 수동 제어 요청 기록."""

    __tablename__ = "dashboard_ac_control_requests"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    aircon_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("aircons.id"))
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id"))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ControlDecision(Base):
    """`control_decisions` 테이블 — 제어 틱마다 남기는 판단 이력.

    원본 O6에는 없던 엔티티 — auth dev seed가 이 테이블에 쓰기 때문에 이식본에서
    함께 매핑한다(위 모듈 docstring "ControlDecision도 이 슬라이스에서" 참조).
    """

    __tablename__ = "control_decisions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    aircon_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("aircons.id"))
    policy_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("control_policies.id"))
    cycle_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    input_indoor_temp: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    input_outdoor_temp: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), default=None)
    input_humidity: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), default=None)
    target_temp: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    decided_action: Mapped[str] = mapped_column(Text)
    decided_temp: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), default=None)
    reasoning: Mapped[dict[str, Any]] = mapped_column(JSONB)
    command_issued: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DeviceCommand(Base):
    """`device_commands` 테이블 — 장치로 발행되는 IR/제어 명령."""

    __tablename__ = "device_commands"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    decision_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("control_decisions.id"), default=None
    )
    aircon_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("aircons.id"), default=None)
    node_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("nodes.id"), default=None)
    hub_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("hubs.id"), default=None)
    member_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("members.id"), default=None)
    command_type: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    source: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'PENDING'"))
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    acked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    error_message: Mapped[Optional[str]] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SensorReading(Base):
    """`sensor_readings` 테이블 — 노드 센서 원측정값. PK는 (measured_at, id) 복합."""

    __tablename__ = "sensor_readings"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    node_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("nodes.id"))
    temperature: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    humidity: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), default=None)
    extra: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SensorReport(Base):
    """`runtime.sensor_reports` 테이블 — 허브가 올리는 원본 센서 리포트 로그."""

    __tablename__ = "sensor_reports"
    __table_args__ = {"schema": "runtime"}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    hub_id: Mapped[str] = mapped_column(Text)
    node_id: Mapped[str] = mapped_column(Text)
    node_type: Mapped[str] = mapped_column(Text)
    temperature: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), default=None)
    humidity: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2), default=None)
    lux: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 2), default=None)
    battery_voltage: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 3), default=None)
    ble_rssi: Mapped[Optional[int]] = mapped_column(Integer, default=None)
    wifi_rssi: Mapped[Optional[int]] = mapped_column(Integer, default=None)
    free_heap: Mapped[Optional[int]] = mapped_column(Integer, default=None)
    uptime_ms: Mapped[Optional[int]] = mapped_column(BigInteger, default=None)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CommandLog(Base):
    """`runtime.command_logs` 테이블 — 허브로 보낸 MQTT 명령 ACK 추적 로그."""

    __tablename__ = "command_logs"
    __table_args__ = {"schema": "runtime"}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    cmd_id: Mapped[int] = mapped_column(Integer)
    hub_id: Mapped[str] = mapped_column(Text)
    target: Mapped[str] = mapped_column(Text)
    type: Mapped[str] = mapped_column(Text)
    payload: Mapped[str] = mapped_column(Text, server_default=text("''"))
    status: Mapped[str] = mapped_column(Text, server_default=text("'pending'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    acked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
