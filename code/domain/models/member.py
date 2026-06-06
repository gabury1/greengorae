from pydantic import BaseModel
from datetime import date, datetime
from typing import Optional
from uuid import UUID


class Member(BaseModel):
    id: UUID
    email: Optional[str] = None
    name: str
    phone: Optional[str] = None
    birthdate: Optional[date] = None
    gender: Optional[str] = None
    region: Optional[str] = None
    oauth_provider: str
    oauth_subject: str
    is_platform_admin: bool = False
    status: str = "active"
    withdrawn_at: Optional[datetime] = None
    terms_agreed_at: Optional[datetime] = None
    privacy_agreed_at: Optional[datetime] = None
    marketing_opt_in: bool = False
    created_at: datetime
    updated_at: datetime


class Membership(BaseModel):
    id: UUID
    member_id: UUID
    store_id: UUID
    store_role: str
    status: str = "active"
    created_at: datetime
    updated_at: datetime


class RefreshToken(BaseModel):
    id: UUID
    member_id: UUID
    expires_at: datetime
    revoked_at: Optional[datetime] = None
    created_at: datetime
