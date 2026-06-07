from pydantic import BaseModel
from datetime import datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID


class Store(BaseModel):
    id: UUID
    name: str
    address: str
    region: str
    store_type: str
    status: str = "ONBOARDING"
    floor_area_m2: Optional[Decimal] = None
    aircon_count: int = 0
    business_hours: Optional[dict] = None
    created_at: datetime
    updated_at: datetime


class StoreInvitation(BaseModel):
    id: UUID
    store_id: UUID
    code_hash: str
    invite_role: str
    expires_at: datetime
    revoked_at: Optional[datetime] = None
    used_at: Optional[datetime] = None
    created_by_member_id: Optional[UUID] = None
    created_at: datetime
