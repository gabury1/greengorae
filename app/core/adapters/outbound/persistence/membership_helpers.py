"""Postgres 어댑터 공유 헬퍼 — 멤버십 조회·생성·"마지막 owner" 보증.

회원 CRUD 어댑터(`PostgresAdminUserRepository`)와 멤버십 어댑터
(`PostgresAdminMembershipRepository`) 양쪽이 **같은 트랜잭션(conn) 안에서** 쓰는 멤버십
조회/생성/방어 로직을 한곳에 둔다. 과거엔 회원 저장소가 멤버십 저장소의 private 메서드를
`self._memberships._fetch_memberships(...)`처럼 직접 호출해 두 저장소가 서로를 알았다 —
그 결합을 끊기 위해 `row_converters.py`와 같은 선례를 따라 이 모듈로 끌어올렸다.

- 클래스 상태에 기대지 않는다 — 전부 `conn`(SQLAlchemy Connection)을 인자로 받는 모듈 함수다.
- 순수 추출이다: SQL·에러 처리·트랜잭션 사용 방식은 옮기기 전(각 저장소의 private 메서드)과
  동일하게 유지했다. 동작을 바꾸지 않았다.
"""

from uuid import UUID

from sqlalchemy import func, insert, literal, select, update
from sqlalchemy.orm import aliased
from uuid6 import uuid7

from app.common.error import AppException, DashboardErrorCode
from app.core.adapters.outbound.persistence.orm.member import MemberRow, MembershipRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.ports.repositories.admin_repository import (
    DashboardMembershipRole,
    DashboardUserMembership,
)

# 멤버십 조회 경로(fetch_memberships·fetch_memberships_for_members·fetch_membership)가
# 공유하는 projection 컬럼 목록(SELECT 목록과 매퍼가 갈리지 않도록 한곳에서 정의). 순서·키는
# 옛 raw SQL과 1:1이고, `.mappings()` 키는 store_name/store_status 라벨을 제외하면 컬럼명 그대로다.
_MEMBERSHIP_COLUMNS = (
    MembershipRow.id,
    MembershipRow.member_id,
    MembershipRow.store_id,
    StoreRow.name.label("store_name"),
    StoreRow.status.label("store_status"),
    MembershipRow.store_role,
    MembershipRow.status,
    MembershipRow.created_at,
    MembershipRow.updated_at,
)


def _membership_from_row(row) -> DashboardUserMembership:
    return DashboardUserMembership(
        id=row["id"],
        member_id=row["member_id"],
        store_id=row["store_id"],
        store_name=row["store_name"],
        store_status=row["store_status"],
        store_role=row["store_role"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def fetch_memberships(conn, member_id: UUID) -> list[DashboardUserMembership]:
    rows = (
        conn.execute(
            select(*_MEMBERSHIP_COLUMNS)
            .join(StoreRow, StoreRow.id == MembershipRow.store_id)
            .where(MembershipRow.member_id == member_id)
            .order_by(
                MembershipRow.status.asc(),
                MembershipRow.created_at.desc(),
                MembershipRow.id.desc(),
            )
        )
        .mappings()
        .all()
    )
    return [_membership_from_row(row) for row in rows]


def fetch_memberships_for_members(
    conn,
    member_ids: list[UUID],
) -> dict[UUID, list[DashboardUserMembership]]:
    if not member_ids:
        return {}
    # 목록 조회의 N+1 방지용 배치 로더: in_(member_ids)로 한 방에 긁어 member_id별로 그룹핑.
    rows = (
        conn.execute(
            select(*_MEMBERSHIP_COLUMNS)
            .join(StoreRow, StoreRow.id == MembershipRow.store_id)
            .where(MembershipRow.member_id.in_(member_ids))
            .order_by(
                MembershipRow.member_id.asc(),
                MembershipRow.status.asc(),
                MembershipRow.created_at.desc(),
                MembershipRow.id.desc(),
            )
        )
        .mappings()
        .all()
    )
    grouped: dict[UUID, list[DashboardUserMembership]] = {member_id: [] for member_id in member_ids}
    for row in rows:
        grouped.setdefault(row["member_id"], []).append(_membership_from_row(row))
    return grouped


def fetch_membership(conn, membership_id: UUID) -> DashboardUserMembership | None:
    row = (
        conn.execute(
            select(*_MEMBERSHIP_COLUMNS)
            .join(StoreRow, StoreRow.id == MembershipRow.store_id)
            .where(MembershipRow.id == membership_id)
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    return _membership_from_row(row)


def ensure_member_not_last_owner(conn, member_id: UUID) -> None:
    # 이 회원이 어느 매장에서든 '마지막 남은 활성 owner'라면 정지/강등 불가.
    # not exists 서브쿼리로 '이 회원 외에 살아있는 active owner가 하나도 없는' 매장이 있는지 탐지.
    # aliased()로 memberships를 owner_membership(바깥)·remaining_owner(안)로 두 번 참조한다.
    owner_membership = aliased(MembershipRow, name="owner_membership")
    remaining_owner = aliased(MembershipRow, name="remaining_owner")
    remaining_member = aliased(MemberRow, name="remaining_member")
    remaining = (
        select(literal(1))
        .select_from(remaining_owner)
        .join(remaining_member, remaining_member.id == remaining_owner.member_id)
        .where(
            remaining_owner.store_id == owner_membership.store_id,
            remaining_owner.member_id != member_id,
            remaining_owner.store_role == "owner",
            remaining_owner.status == "active",
            remaining_member.status == "active",
            remaining_member.withdrawn_at.is_(None),
        )
    )
    row = conn.execute(
        select(owner_membership.store_id)
        .where(
            owner_membership.member_id == member_id,
            owner_membership.store_role == "owner",
            owner_membership.status == "active",
            ~remaining.exists(),
        )
        .limit(1)
    ).first()
    if row is not None:
        raise AppException(DashboardErrorCode.DASHBOARD_LAST_OWNER_FORBIDDEN)


def ensure_member_and_store_connectable(
    conn,
    *,
    member_id: UUID,
    store_id: UUID,
) -> None:
    # 소속 부여/재활성화의 선행조건: 회원은 active&미탈퇴여야, 매장은 존재하며 ACTIVE/ONBOARDING이어야.
    # 두 행 모두 for update로 잠가 검사~쓰기 사이의 상태 변화를 방지.
    member = (
        conn.execute(
            select(MemberRow.status, MemberRow.withdrawn_at)
            .where(MemberRow.id == member_id)
            .with_for_update()
        )
        .mappings()
        .first()
    )
    if member is None or member["status"] != "active" or member["withdrawn_at"] is not None:
        raise AppException(DashboardErrorCode.DASHBOARD_USER_NOT_FOUND)
    store = (
        conn.execute(select(StoreRow.status).where(StoreRow.id == store_id).with_for_update())
        .mappings()
        .first()
    )
    if store is None:
        raise AppException(DashboardErrorCode.STORE_NOT_FOUND)
    # 폐점/휴면 등 비운영 상태 매장에는 신규 소속 연결 금지.
    if store["status"] not in ("ACTIVE", "ONBOARDING"):
        raise AppException(DashboardErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT)


def ensure_no_active_membership_in_other_store(
    conn,
    member_id: UUID,
    store_id: UUID,
) -> None:
    # 불변식: 한 회원은 동시에 한 매장에만 active. 대상 매장 외에 active 소속이 있으면 거부.
    row = conn.execute(
        select(literal(1))
        .where(
            MembershipRow.member_id == member_id,
            MembershipRow.store_id != store_id,
            MembershipRow.status == "active",
        )
        .limit(1)
    ).first()
    if row is not None:
        raise AppException(DashboardErrorCode.DASHBOARD_MEMBER_ALREADY_ACTIVE_IN_STORE)


def lock_member_store_membership(conn, member_id: UUID, store_id: UUID):
    return (
        conn.execute(
            select(
                MembershipRow.id,
                MembershipRow.member_id,
                MembershipRow.store_id,
                MembershipRow.store_role,
                MembershipRow.status,
            )
            .where(
                MembershipRow.member_id == member_id,
                MembershipRow.store_id == store_id,
            )
            .with_for_update()
        )
        .mappings()
        .first()
    )


def create_or_reactivate_membership_in_tx(
    conn,
    *,
    member_id: UUID,
    store_id: UUID,
    store_role: DashboardMembershipRole,
) -> DashboardUserMembership:
    # 트랜잭션을 여는 게 아니라 '이미 열린 conn'을 받는 헬퍼 → create_user/transfer 등과 원자적으로 합성 가능.
    ensure_member_and_store_connectable(
        conn,
        member_id=member_id,
        store_id=store_id,
    )
    existing = lock_member_store_membership(conn, member_id, store_id)
    # 이미 active인 소속이 있으면 멱등 처리하되, 요청 role이 기존과 다르면 충돌로 거부.
    if existing is not None and existing["status"] == "active":
        if existing["store_role"] != store_role:
            raise AppException(DashboardErrorCode.DASHBOARD_ACTIVE_MEMBERSHIP_ROLE_CONFLICT)
        membership = fetch_membership(conn, existing["id"])
        assert membership is not None
        return membership

    ensure_no_active_membership_in_other_store(conn, member_id, store_id)
    if existing is not None:
        # 비활성 소속 행이 있으면 새로 만들지 않고 재활성화(같은 매장 중복 행 누적 방지).
        membership_id = existing["id"]
        conn.execute(
            update(MembershipRow)
            .where(MembershipRow.id == membership_id)
            .values(
                store_role=store_role,
                status="active",
                updated_at=func.now(),
            )
        )
    else:
        membership_id = uuid7()
        conn.execute(
            insert(MembershipRow).values(
                id=membership_id,
                member_id=member_id,
                store_id=store_id,
                store_role=store_role,
                status="active",
            )
        )
    membership = fetch_membership(conn, membership_id)
    assert membership is not None
    return membership
