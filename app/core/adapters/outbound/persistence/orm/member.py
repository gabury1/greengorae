"""`members`/`memberships` declarative 모델 (O3).

근거: 07-ORM-전환-설계.md §4-3(declarative 모델 배치)·§5-1(선행 O1/O2 템플릿
확장)·R5(락 시맨틱 이식 — dashboard_user는 advisory lock + FOR UPDATE가
가장 밀집된 repo). 손작성 마이그레이션
(`migrations/versions/20260606_0001_mvp_schema.py:38-61,150-165`)의
컬럼·타입·server_default와 정확히 일치시킨다(R1 드리프트 방지).

## `Membership.store_id → stores.id` FK 복원
과거 이 파일이 작성될 땐 `stores`가 아직 이 `Base.metadata`에 매핑되지
않아(O6 몫) `store_id`에 FK를 붙일 수 없었다 — 미매핑 테이블을 문자열로
가리키는 `ForeignKey`는 `Base.metadata.create_all()`/`sorted_tables`가
의존순서를 정렬하며 `NoReferencedTableError`로 죽기 때문이다. 이제
`orm/store.py`(O6)가 `Store`를 같은 `Base.metadata`에 매핑했으므로 타깃이
해소된다 — DB 레벨 FK(`fk_memberships_store_id_stores`)를 ORM에도 복원한다.
`Membership.member_id → Member.id`도 같은 파일/메타데이터 안에서 해소되므로
FK를 유지한다(O1의 `work_order_id` FK 패턴과 동일).

## CHECK 제약/부분 UNIQUE는 ORM에 안 옮긴다
`ck_members_oauth_provider`·`ck_members_status`·`ck_memberships_store_role`·
`ck_memberships_status`, 부분 UNIQUE 인덱스
(`uq_memberships_active_member_one_store` 등)는 DB가 이미 강제한다.
SQLAlchemy `CheckConstraint`/`Index`로 중복 선언하면 손작성 마이그레이션과의
2번째 진실원이 하나 더 늘 뿐이라(§4-2 R1 드리프트 부담) 컬럼
타입/nullable/server_default만 미러링한다.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class Member(Base):
    """`members` 테이블 — 대시보드 사용자(플랫폼 admin 겸용)."""

    __tablename__ = "members"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    email: Mapped[Optional[str]] = mapped_column(Text, default=None)
    name: Mapped[str] = mapped_column(Text)
    phone: Mapped[Optional[str]] = mapped_column(Text, default=None)
    birthdate: Mapped[Optional[date]] = mapped_column(Date, default=None)
    gender: Mapped[Optional[str]] = mapped_column(Text, default=None)
    region: Mapped[Optional[str]] = mapped_column(Text, default=None)
    oauth_provider: Mapped[str] = mapped_column(Text)
    oauth_subject: Mapped[str] = mapped_column(Text)
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    status: Mapped[str] = mapped_column(Text, server_default=text("'active'"))
    withdrawn_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    terms_agreed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    privacy_agreed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    marketing_opt_in: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Membership(Base):
    """`memberships` 테이블 — member↔store 소속(role/status)."""

    __tablename__ = "memberships"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id"))
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    store_role: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'active'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
