"""`zone_operation_modes` declarative 모델 — 존 운영 모드 지시 한 행."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.domain.models.zone.enums.operation_mode import OperationMode

from app.core.adapters.outbound.persistence.orm.base import Base


def _sql_values(enum_type) -> str:
    """도메인 enum 의 값 목록을 CHECK 제약에 넣을 SQL 리터럴로 만든다.

    값 목록을 손으로 베끼면 도메인과 스키마가 갈린다 — enum 에 값이 하나 늘 때 한쪽만
    고치는 사고가 난다. `orm/zone.py`·`orm/device.py`·`orm/member.py` 가 같은 이유로 같은
    helper 를 든다(어댑터가 도메인을 참조하는 방향이라 헥사고날 레이어 계약 `adapters →
    domain.models` 에 어긋나지 않는다). 실제 DB 반영은 마이그레이션이 별도로 진다.
    """
    return ", ".join(f"'{member.value}'" for member in enum_type)


class ZoneOperationModeRow(Base):
    """`zone_operation_modes` 테이블 — 존 운영 모드 지시 하나.

    - `mode` 어휘의 정본은 도메인 `OperationMode` 다. 아래 CHECK 가 그 enum 에서
      조립되므로 값을 더하면 저장 제약도 함께 움직인다(`OperationMode` docstring 의 짝).
    - **행이 하나도 없는 존이 정상이다.** 존이 태어나면 이 표에 행이 0개이고, 그때 모드는
      `AUTO` 다 — 그 판정은 스키마가 아니라 `ZoneModeService.resolve_mode` 가 진다.
      그래서 이 표에는 "기본 행" 을 넣는 자리가 없다.
    """

    __tablename__ = "zone_operation_modes"
    __table_args__ = (
        # 제약 이름은 **완성형 하드코딩**이다. `NAMING_CONVENTION` 에 `ck` 키가 일부러
        # 없어서(base.py 참조) 조합이 아니라 이 이름 그대로 나간다. 표 이름을 줄이지
        # 않는다 — 이 레포의 제약 이름은 전부 `ck_<테이블>_<컬럼>` 이고 축약 선례가 0건이다.
        CheckConstraint(f"mode IN ({_sql_values(OperationMode)})", name="ck_zone_operation_modes_mode"),
        # 판정 질의가 `WHERE zone_id = ? AND effective_at <= now() AND cancelled_at IS NULL
        # ORDER BY effective_at DESC LIMIT 1` 이라 `(zone_id, effective_at desc)` 앞머리로
        # 닫힌다. **방향을 `desc` 로 박는 것이 요점이다** — 뒤집으면 별도 정렬이 붙고,
        # 그때 실패 모드는 빨간불이 아니라 느려짐이라 아무도 못 본다.
        # `cancelled_at` 은 인덱스에 안 넣는다: 살아 있는 행이 대부분이라 걸러 낼 것이 거의
        # 없고, 부분 인덱스로 만들면 취소된 행을 읽는 질의(*"언제 취소됐나"*)가 못 탄다.
        Index("ix_zone_operation_modes_zone_effective", "zone_id", text("effective_at desc")),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    # NO ACTION 이다(ondelete 를 안 준다) — 위 docstring 의 근거. 존 삭제 슬롯이 이 표의
    # 해당 행들을 먼저 지워야 한다.
    zone_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("zones.id"))
    mode: Mapped[str] = mapped_column(Text)
    # 언제부터 효력인가. 미래 값이 곧 복귀 예약이라 이 칸에 상한이 없다.
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    # 누른 사람. 이관·시스템이 만든 행에는 값이 없다.
    actor_member_id: Mapped[Optional[uuid.UUID]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
