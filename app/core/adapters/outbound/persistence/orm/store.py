"""`stores` declarative 모델.

- StoreRow가 이 파일에서 처음 매핑돼, 다른 파일의 `*.store_id → stores.id` FK가 해소된다.
- JSONB 컬럼(`business_hours`/`schedule`)은 값 전체 재할당이라
  `MutableDict.as_mutable(...)`이 불필요.
- DB CHECK 제약을 `__table_args__`에 미러링한다(D25 — ORM이 스키마 진실원).
- `relationship()` 없음.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, Numeric, Text, func, text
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


class StoreRow(Base):
    """`stores` 테이블 — 매장. 이 파일에서 최초 매핑(위 모듈 docstring 참조)."""

    __tablename__ = "stores"
    __table_args__ = (
        CheckConstraint(
            "status IN ('ACTIVE', 'INACTIVE', 'ONBOARDING', 'ARCHIVED')",
            name="ck_stores_status",
        ),
        CheckConstraint("floor_area_m2 is null or floor_area_m2 > 0", name="ck_stores_floor_area_m2"),
        CheckConstraint("aircon_count >= 0", name="ck_stores_aircon_count"),
    )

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
