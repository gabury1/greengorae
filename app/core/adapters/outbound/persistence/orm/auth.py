"""`refresh_tokens`/`store_invitations` declarative 모델 (O5).

근거: 07-ORM-전환-설계.md §4-3(declarative 모델 배치)·§5-1(선행 O1/O2/O3
템플릿 확장)·R5(락 시맨틱 이식 — advisory lock은 O5도 대상). 손작성
마이그레이션(`migrations/versions/20260606_0001_mvp_schema.py:182-215`)의
컬럼·타입·server_default와 정확히 일치시킨다(R1 드리프트 방지).

`members`/`memberships`는 O3(`orm/dashboard_user.py`)가 이미 매핑했다 —
같은 물리 테이블을 이 파일에서 다시 선언하면 SQLAlchemy가 같은
`Base.metadata`에 동일 `__tablename__`을 중복 등록하려다 죽는다
(`InvalidRequestError: Table 'members' is already defined`). auth
저장소가 `Membership` 엔티티(초대 수락 시 멤버십 생성)를 써야 할 땐
`orm/dashboard_user.py`의 클래스를 그대로 import해 재사용한다.

## `StoreInvitation.store_id → stores.id` FK 복원
과거 이 파일이 작성될 땐 `stores`가 아직 이 `Base.metadata`에 매핑되지
않아(O6 몫) `store_id`에 FK를 붙일 수 없었다 — 미매핑 테이블을 문자열로
가리키는 `ForeignKey`는 `Base.metadata.create_all()`/`sorted_tables`가
의존순서를 정렬하며 `NoReferencedTableError`로 죽기 때문이다. 이제
`orm/store.py`(O6)가 `Store`를 같은 `Base.metadata`에 매핑했으므로 타깃이
해소된다 — DB 레벨 FK(`fk_store_invitations_store_id_stores`)를 ORM에도
복원한다. `RefreshToken.member_id`·`StoreInvitation.created_by_member_id →
members.id`도 `members`(O3 매핑) 타깃이 같은 metadata에 있으므로 FK를
유지한다(O1의 `work_order_id`/O3의 `member_id` 패턴과 동일).

## CHECK 제약/부분 UNIQUE는 ORM에 안 옮긴다
`ck_store_invitations_invite_role`, 부분 UNIQUE 인덱스
(`uq_refresh_tokens_active_member`)는 DB가 이미 강제한다. SQLAlchemy
`CheckConstraint`/`Index`로 중복 선언하면 손작성 마이그레이션과의 2번째
진실원이 하나 더 늘 뿐이라(§4-2 R1 드리프트 부담) 컬럼
타입/nullable/server_default만 미러링한다.

## JSONB 없음
auth 자신의 테이블(`refresh_tokens`/`store_invitations`, 그리고 재사용하는
`members`/`memberships`)에는 JSONB 컬럼이 없다. `postgres_auth_repository.py`가
raw로 다루는 JSONB(`ensure_dev_membership_context`의 dev seed용
`jsonb_build_object`/`jsonb_build_array`)는 `stores`/`control_policies`/
`sensor_readings`/`control_decisions`/`device_commands` 등 아직 미매핑이거나
raw-by-policy로 판정된 테이블에 대한 것이라 이 파일이 다룰 엔티티 컬럼이
아니다. R6(JSONB 컬럼 정책)의 실제 최초 실증은 O2(`control_overrides.payload`,
`orm/control_override.py`)이며, O5는 이를 그대로 계승한다(추가 정책 불필요).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class RefreshToken(Base):
    """`refresh_tokens` 테이블 — member당 활성 토큰 1개(부분 UNIQUE는 DB가 강제)."""

    __tablename__ = "refresh_tokens"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    member_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("members.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StoreInvitation(Base):
    """`store_invitations` 테이블 — 매장 연결키(초대코드) 해시 저장."""

    __tablename__ = "store_invitations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id"))
    code_hash: Mapped[str] = mapped_column(Text)
    invite_role: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    created_by_member_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("members.id"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
