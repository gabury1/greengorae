from pydantic import BaseModel
from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID


class ControlPolicy(BaseModel):
    id: UUID
    store_id: UUID
    aircon_id: Optional[UUID] = None
    name: str
    mode: str = "AUTO_CONTROL"
    status: str = "ACTIVE"
    min_target_temp: Decimal
    max_target_temp: Decimal
    default_target_temp: Decimal
    temperature_deadband_c: Decimal
    min_command_interval_seconds: int
    business_hours_only: bool = True
    parameters: Optional[dict] = None
    created_at: datetime
    updated_at: datetime


class ControlDecision(BaseModel):
    id: UUID
    store_id: UUID
    aircon_id: UUID
    policy_id: UUID
    cycle_at: datetime
    input_indoor_temp: Decimal
    input_outdoor_temp: Optional[Decimal] = None
    input_humidity: Optional[Decimal] = None
    target_temp: Decimal
    decided_action: str
    decided_temp: Optional[Decimal] = None
    reasoning: dict
    command_issued: bool = False
    created_at: datetime


class DeviceCommand(BaseModel):
    id: UUID
    decision_id: Optional[UUID] = None
    aircon_id: Optional[UUID] = None
    node_id: Optional[UUID] = None
    hub_id: Optional[UUID] = None
    member_id: Optional[UUID] = None
    command_type: str
    payload: dict
    source: str
    status: str = "PENDING"
    sent_at: Optional[datetime] = None
    acked_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    error_message: Optional[str] = None
    created_at: datetime


class ComfortFeedback(BaseModel):
    id: UUID
    store_id: UUID
    member_id: UUID
    feedback_type: str
    created_at: datetime


class DashboardAcControlRequest(BaseModel):
    id: UUID
    store_id: UUID
    aircon_id: UUID
    member_id: UUID
    payload: dict
    created_at: datetime
