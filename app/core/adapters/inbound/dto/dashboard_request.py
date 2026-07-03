from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.core.domain.models.schedule import StoreSchedule


class CreateStoreRequest(BaseModel):
    name: str
    store_type: str
    address: str = ""


class ManualControlRequest(BaseModel):
    aircon_id: str
    power: str
    target_temp_c: Optional[float] = None
    mode: Optional[str] = None
    fan: Optional[str] = None
    swing: Optional[str] = None


class CreateAirconRequest(BaseModel):
    name: str
    brand: str
    protocol: str
    rated_kw: Decimal = Field(gt=0)
    model: Optional[str] = None
    install_location: Optional[str] = None


class PairNodeItem(BaseModel):
    node_type: str
    node_id: UUID


class PairNodesRequest(BaseModel):
    nodes: list[PairNodeItem]


class RegisterHubRequest(BaseModel):
    mac_address: str
    name: str


# ── 스케줄 / 오버라이드 요청 DTO ──────────────────────────────────────────

# 도메인 모델이 스키마 SoT이며 모든 검증 로직을 포함하므로 직접 사용
StoreScheduleRequest = StoreSchedule


class CreateOverrideRequest(BaseModel):
    """오버라이드 생성 요청. effective_from 생략 시 서버 now 주입."""

    kind: Literal["off", "on", "setpoint", "probe"]
    payload: Optional[dict[str, Any]] = None
    effective_from: Optional[datetime] = None
    effective_until: Optional[datetime] = None  # setpoint는 서버 계산, FE 값 무시

    @model_validator(mode="after")
    def validate_setpoint_payload(self) -> "CreateOverrideRequest":
        if self.kind == "setpoint":
            if self.payload is None or self.payload.get("target_temp_c") is None:
                raise ValueError(
                    "setpoint 오버라이드는 payload.target_temp_c가 필수입니다"
                )
            temp = self.payload["target_temp_c"]
            if not (18.0 <= float(temp) <= 30.0):
                raise ValueError(
                    f"target_temp_c 범위 오류: {temp} (허용: 18~30℃)"
                )
        return self
