"""Postgres 어댑터 공유 헬퍼 — 멤버십 조회·생성·"마지막 owner" 보증.

회원 CRUD 어댑터(`PostgresAdminUserRepository`)와 멤버십 어댑터
(`PostgresAdminMembershipRepository`) 양쪽이 **같은 트랜잭션(session) 안에서** 쓰는 멤버십
조회/생성/방어 로직을 한곳에 둔다. 과거엔 회원 저장소가 멤버십 저장소의 private 메서드를
`self._memberships._fetch_memberships(...)`처럼 직접 호출해 두 저장소가 서로를 알았다 —
그 결합을 끊기 위해 `row_converters.py`와 같은 선례를 따라 이 모듈로 끌어올렸다.

- 클래스 상태에 기대지 않는다 — 전부 `session`(SQLAlchemy `Session`)을 인자로 받는 모듈 함수다.
  호출자(`PostgresAdminUserRepository`·`PostgresAdminMembershipRepository`)가 `write_tx()`로
  연 `Session`을 그대로 넘긴다 — Connection이 아니라 Session이 실제 계약이다. Core
  `select()`/`insert()`/`update()` 표현식은 `Session.execute()`에서도 `Connection.execute()`와
  동일하게 동작해 이 함수들을 그대로 재사용할 수 있다.
- SQL·트랜잭션 사용 방식은 바뀌지 않았다(같은 쿼리, 같은 순서, 같은 락).
- 불변식 위반을 감지하면 `AppException(MemberErrorCode.*)`를 직접 던진다(전용 도메인
  예외 타입을 거치지 않는다) — member/membership 도메인이 소유하는 실패라 저장소가 도메인
  코드를 바로 실어도 무방하다(Exception 부품 §7). HTTP로의 실제 번역은 여전히 어댑터
  경계(`app.common.error.error_handler`) 한 곳의 몫이다. "마지막 owner"·"연결 가능"
  판정처럼 DB 조회 결과가 있어야 결정되는 규칙은 `membership_rules_service`의 순수 함수(조회
  결과를 bool/str 인자로만 받고, 실패 시 AppException을 직접 던짐)에 위임하고, 이 파일은
  조회(및 `FOR UPDATE` 락)만 진다.
"""

from uuid import UUID

from sqlalchemy import func, insert, literal, select, update
from sqlalchemy.orm import aliased
from uuid6 import uuid7

from app.common.error import AppException, MemberErrorCode
from app.core.adapters.outbound.persistence.orm.member import MemberRow, MembershipRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.domain.services.member import membership_rules_service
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


def fetch_memberships(session, member_id: UUID) -> list[DashboardUserMembership]:
    rows = (
        session.execute(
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
    session,
    member_ids: list[UUID],
) -> dict[UUID, list[DashboardUserMembership]]:
    if not member_ids:
        return {}
    # 목록 조회의 N+1 방지용 배치 로더: in_(member_ids)로 한 방에 긁어 member_id별로 그룹핑.
    rows = (
        session.execute(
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


def fetch_membership(session, membership_id: UUID) -> DashboardUserMembership | None:
    row = (
        session.execute(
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


def _fetch_has_last_owner_conflict(session, member_id: UUID) -> bool:
    # 이 회원이 어느 매장에서든 '마지막 남은 활성 owner'인지 조회(정지/강등 판정용 사실만 반환).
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
    row = session.execute(
        select(owner_membership.store_id)
        .where(
            owner_membership.member_id == member_id,
            owner_membership.store_role == "owner",
            owner_membership.status == "active",
            ~remaining.exists(),
        )
        .limit(1)
    ).first()
    return row is not None


def ensure_member_not_last_owner(session, member_id: UUID) -> None:
    """이 회원을 정지/강등해도 매장에 owner가 남는지 조회하고, 마지막 owner면 판정을 위임한다.

    조회(이 함수)와 판정(`membership_rules_service.ensure_not_last_owner`)을 가른다 — 판정
    자체("남은 owner가 0명이면 금지")는 DB 기술과 무관한 사실이라 도메인 서비스가 지고, 이
    함수는 그 사실을 세는 SQL만 진다.

    Args:
        session: write_tx()가 연 트랜잭션 내 SQLAlchemy Session.
        member_id: 정지/강등 대상 회원.
    Raises:
        AppException: 이 회원이 어느 매장에서든 마지막 남은 active owner면
            MemberErrorCode.DASHBOARD_LAST_OWNER_FORBIDDEN(409).
    """
    conflict = _fetch_has_last_owner_conflict(session, member_id)
    membership_rules_service.ensure_not_last_owner(has_no_remaining_active_owner=conflict)


def _fetch_member_connectable(session, member_id: UUID) -> bool:
    # for update로 잠가 검사~쓰기 사이의 상태 변화를 방지. 판정에 필요한 사실(연결 가능한지)만 반환.
    member = (
        session.execute(
            select(MemberRow.status, MemberRow.withdrawn_at)
            .where(MemberRow.id == member_id)
            .with_for_update()
        )
        .mappings()
        .first()
    )
    return member is not None and member["status"] == "active" and member["withdrawn_at"] is None


def _fetch_store_status_for_connect(session, store_id: UUID) -> str | None:
    store = (
        session.execute(select(StoreRow.status).where(StoreRow.id == store_id).with_for_update())
        .mappings()
        .first()
    )
    return store["status"] if store is not None else None


def ensure_member_and_store_connectable(
    session,
    *,
    member_id: UUID,
    store_id: UUID,
) -> None:
    """소속 부여/재활성화의 선행조건(회원 active&미탈퇴, 매장 존재&운영 상태)을 조회하고 판정한다.

    회원 쪽을 먼저 조회·판정해 실패하면 매장 행을 조회(및 `FOR UPDATE` 잠금)하지 않고 바로
    끝낸다 — 원래 SQL 헬퍼의 짧은 회로를 그대로 보존한다.

    Args:
        session: write_tx()가 연 트랜잭션 내 SQLAlchemy Session.
        member_id: 연결하려는 회원.
        store_id: 연결하려는 매장.
    Raises:
        AppException: 회원이 없거나 active·미탈퇴 상태가 아니면
            MemberErrorCode.DASHBOARD_USER_NOT_FOUND(404). 매장이 없으면
            StoreErrorCode.STORE_NOT_FOUND(404). 매장이 있어도 ACTIVE/ONBOARDING이 아닌
            비운영 상태면 MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT(409).
    """
    member_connectable = _fetch_member_connectable(session, member_id)
    membership_rules_service.ensure_member_connectable(member_connectable=member_connectable)
    store_status = _fetch_store_status_for_connect(session, store_id)
    membership_rules_service.ensure_store_connectable(store_status=store_status)


def ensure_no_active_membership_in_other_store(
    session,
    member_id: UUID,
    store_id: UUID,
) -> None:
    """ "한 회원은 동시에 한 매장에만 active" 불변식을 조회하고 판정한다.

    Args:
        session: write_tx()가 연 트랜잭션 내 SQLAlchemy Session.
        member_id: 대상 회원.
        store_id: 지금 연결하려는(예외로 둘) 매장.
    Raises:
        AppException: 대상 매장 외에 이미 active 소속이 있으면
            MemberErrorCode.DASHBOARD_MEMBER_ALREADY_ACTIVE_IN_STORE(409).
    """
    row = session.execute(
        select(literal(1))
        .where(
            MembershipRow.member_id == member_id,
            MembershipRow.store_id != store_id,
            MembershipRow.status == "active",
        )
        .limit(1)
    ).first()
    membership_rules_service.ensure_no_other_active_membership(
        has_active_membership_elsewhere=row is not None
    )


def lock_member_store_membership(session, member_id: UUID, store_id: UUID):
    return (
        session.execute(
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
    session,
    *,
    member_id: UUID,
    store_id: UUID,
    store_role: DashboardMembershipRole,
) -> DashboardUserMembership:
    # 트랜잭션을 여는 게 아니라 '이미 열린 session'을 받는 헬퍼 → create_user/transfer 등과 원자적으로 합성 가능.
    ensure_member_and_store_connectable(
        session,
        member_id=member_id,
        store_id=store_id,
    )
    existing = lock_member_store_membership(session, member_id, store_id)
    # 이미 active인 소속이 있으면 멱등 처리하되, 요청 role이 기존과 다르면 충돌로 거부.
    if existing is not None and existing["status"] == "active":
        if existing["store_role"] != store_role:
            raise AppException(MemberErrorCode.DASHBOARD_ACTIVE_MEMBERSHIP_ROLE_CONFLICT)
        membership = fetch_membership(session, existing["id"])
        assert membership is not None
        return membership

    ensure_no_active_membership_in_other_store(session, member_id, store_id)
    if existing is not None:
        # 비활성 소속 행이 있으면 새로 만들지 않고 재활성화(같은 매장 중복 행 누적 방지).
        membership_id = existing["id"]
        session.execute(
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
        session.execute(
            insert(MembershipRow).values(
                id=membership_id,
                member_id=member_id,
                store_id=store_id,
                store_role=store_role,
                status="active",
            )
        )
    membership = fetch_membership(session, membership_id)
    assert membership is not None
    return membership
