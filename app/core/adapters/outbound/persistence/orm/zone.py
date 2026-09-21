"""`zones` declarative 모델 — 매장 안의 한 공간."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.domain.models.zone.enums.zone_status import ZoneStatus

from app.core.adapters.outbound.persistence.orm.base import Base


def _sql_values(enum_type) -> str:
    """도메인 enum 의 값 목록을 CHECK 제약에 넣을 SQL 리터럴로 만든다.

    값 목록을 손으로 베끼면 도메인과 스키마가 갈린다 — enum 에 값이 하나 늘 때 한쪽만
    고치는 사고가 난다. `orm/device.py`·`orm/member.py` 가 같은 이유로 같은 helper 를
    든다(어댑터가 도메인을 참조하는 방향이라 헥사고날 레이어 계약 `adapters →
    domain.models` 에 어긋나지 않는다). 실제 DB 반영은 마이그레이션이 별도로 진다.
    """
    return ", ".join(f"'{member.value}'" for member in enum_type)


class ZoneRow(Base):
    """`zones` 테이블 — 매장 안의 한 공간(존).

    - `name` 은 매장이 부르는 말이다("라운지" · "컴퓨터존"). 이 컬럼은 `text` 라 길이 상한을
      안 건다 — `ZoneErrorCode` 에도 값 규칙 위반을 말할 어휘가 없어서, 그 상한을 지는 것은
      채널 DTO 뿐이다(`dashboard_request._ZONE_NAME_MAX_LENGTH` = 100. 그래서 DB 에는 그보다
      긴 이름도 들어갈 수 있고, 그 경로는 채널을 안 지나는 자리뿐이다).
    - `status` 어휘의 정본은 도메인 `ZoneStatus` 다. 아래 CHECK 가 그 enum 에서 조립되므로
      값을 더하면 저장 제약도 함께 움직인다(`ZoneStatus` docstring 의 짝).
    """

    __tablename__ = "zones"
    __table_args__ = (
        # 제약 이름은 **완성형 하드코딩**이다. `NAMING_CONVENTION` 에 `ck` 키가 일부러
        # 없어서(base.py 참조) 조합이 아니라 이 이름 그대로 나간다.
        CheckConstraint(f"status IN ({_sql_values(ZoneStatus)})", name="ck_zones_status"),
        # 매장 안에서 존 이름은 하나. **부분 UNIQUE 다** — `lower(name)` 이라 대소문자
        # 차이를 같은 이름으로 보고, `ACTIVE` 만 검사해 접은 존의 이름은 재사용할 수 있다.
        # 그래서 이 조합은 `find_by` 후보가 아니다(술어 밖 INACTIVE 행이 여럿 —
        # `tests/unit/test_orm_conventions.py` 의 `_CONDITIONAL_UNIQUE_INDEXES`).
        Index(
            "uq_zones_store_id_name",
            "store_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
        Index("ix_zones_store_id", "store_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    name: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'ACTIVE'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
