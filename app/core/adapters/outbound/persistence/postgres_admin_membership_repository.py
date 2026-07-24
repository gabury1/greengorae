"""Postgres 구현 — 멤버십·점주 소유권 저장소 어댑터.

멤버십 조회/부여·재활성/변경/아카이브와 점주 이관을 ORM(SQLAlchemy select/insert/update)
구문으로 구현한다. "마지막 owner" 보호, "한 회원은 한 매장에만 active" 불변식을 트랜잭션
내에서 강제한다. 회원 CRUD 어댑터(PostgresAdminUserRepository)가 초기 멤버십 동봉 생성·회원
소속 목록 조립을 위해 이 어댑터의 멤버십 헬퍼를 주입받아 재사용한다.

`engine.connect()`/`engine.begin()` 커넥션 경계는 그대로 두고 쿼리 본문만 ORM 구문으로 옮겼다
(session 이관은 별도 항목). 마지막-owner 방어는 상관 `not exists` + 자기조인이라 `aliased()`로
같은 테이블을 두 번 참조하고, 서브쿼리를 `select_from(alias).join(other_alias, on)`으로 짠다
(`aliased.__table__.join()`은 missing FROM-clause로 죽는다). 행은 기존과 동일하게
`.mappings()`로 컬럼명 dict로 받아 `_membership_from_row` 매퍼를 그대로 재사용한다.
"""

from uuid import UUID

from sqlalchemy import func, insert, literal, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased
from uuid6 import uuid7

from app.common.error import AppException, DashboardErrorCode
from app.core.adapters.outbound.persistence.orm.member import MemberRow, MembershipRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.ports.repositories.admin_repository import (
    DashboardMembershipRole,
    DashboardOwnerTransfer,
    DashboardUserMembership,
)

# 멤버십 조회 3경로(_fetch_memberships·_fetch_memberships_for_members·_fetch_membership)가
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


class PostgresAdminMembershipRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def list_memberships(self, member_id: UUID) -> list[DashboardUserMembership] | None:
        with self.engine.connect() as conn:
            # 회원 부재와 "소속 없음(빈 리스트)"을 구분하기 위해 존재 여부를 먼저 확인(None vs []).
            if self._member_exists(conn, member_id) is False:
                return None
            return self._fetch_memberships(conn, member_id)

    def create_or_reactivate_membership(
        self,
        *,
        member_id: UUID,
        store_id: UUID,
        store_role: DashboardMembershipRole,
    ) -> DashboardUserMembership:
        try:
            with self.engine.begin() as conn:
                membership = self._create_or_reactivate_membership_in_tx(
                    conn,
                    member_id=member_id,
                    store_id=store_id,
                    store_role=store_role,
                )
            return membership
        except IntegrityError as exc:
            raise AppException(DashboardErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT) from exc

    def update_membership(
        self,
        *,
        member_id: UUID,
        membership_id: UUID,
        fields: dict,
    ) -> DashboardUserMembership | None:
        if not fields:
            raise AppException(DashboardErrorCode.DASHBOARD_INVALID_USER_PAYLOAD)
        try:
            with self.engine.begin() as conn:
                row = self._lock_membership(conn, member_id, membership_id)
                if row is None:
                    return None
                new_role = fields.get("store_role", row["store_role"])
                new_status = fields.get("status", row["status"])
                # 활성 owner에서 벗어나는(강등 또는 비활성) 변경이면 마지막 owner 방어.
                if row["store_role"] == "owner" and row["status"] == "active":
                    if new_role != "owner" or new_status != "active":
                        self._ensure_membership_not_last_owner(conn, membership_id)

                # 비활성→active 재활성화 시에만 연결 가능성/타 매장 중복 active 불변식 검증.
                if new_status == "active" and row["status"] != "active":
                    self._ensure_member_and_store_connectable(
                        conn,
                        member_id=member_id,
                        store_id=row["store_id"],
                    )
                    self._ensure_no_active_membership_in_other_store(
                        conn,
                        member_id,
                        row["store_id"],
                    )
                # store_role·status만 화이트리스트로 갱신(임의 필드 주입 차단). 값이 하나라도 있으면
                # updated_at=now()와 함께 UPDATE, 없으면 무의미한 UPDATE 방지(빈 SET 스킵).
                values = {}
                for key in ("store_role", "status"):
                    if key in fields:
                        values[key] = fields[key]
                if values:
                    values["updated_at"] = func.now()
                    conn.execute(
                        update(MembershipRow).where(MembershipRow.id == membership_id).values(**values)
                    )
                membership = self._fetch_membership(conn, membership_id)
            return membership
        except IntegrityError as exc:
            raise AppException(DashboardErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT) from exc

    def archive_membership(
        self,
        *,
        member_id: UUID,
        membership_id: UUID,
    ) -> DashboardUserMembership | None:
        # 아카이브도 물리 삭제가 아닌 status='archived' 전이 → update_membership 규칙(마지막 owner 방어 등)을 재사용.
        return self.update_membership(
            member_id=member_id,
            membership_id=membership_id,
            fields={"status": "archived"},
        )

    def transfer_store_owner(
        self,
        *,
        store_id: UUID,
        member_id: UUID,
    ) -> DashboardOwnerTransfer:
        try:
            with self.engine.begin() as conn:
                self._ensure_member_and_store_connectable(
                    conn,
                    member_id=member_id,
                    store_id=store_id,
                )
                self._ensure_no_active_membership_in_other_store(
                    conn,
                    member_id,
                    store_id,
                )

                # 대상 회원의 해당 매장 소속이 이미 있으면 owner로 승격, 없으면 새로 삽입(upsert 성격).
                target_row = self._lock_member_store_membership(conn, member_id, store_id)
                if target_row is None:
                    target_id = uuid7()
                    conn.execute(
                        insert(MembershipRow).values(
                            id=target_id,
                            member_id=member_id,
                            store_id=store_id,
                            store_role="owner",
                            status="active",
                        )
                    )
                else:
                    target_id = target_row["id"]
                    conn.execute(
                        update(MembershipRow)
                        .where(MembershipRow.id == target_id)
                        .values(
                            store_role="owner",
                            status="active",
                            updated_at=func.now(),
                        )
                    )

                owner = self._fetch_membership(conn, target_id)
            assert owner is not None
            return DashboardOwnerTransfer(
                store_id=store_id,
                owner=owner,
                # 기존 owner 강등은 이 연산 범위 밖(스키마상 다중 owner 허용) → previous_owner는 표기하지 않음.
                previous_owner=None,
            )
        except IntegrityError as exc:
            raise AppException(DashboardErrorCode.DASHBOARD_OWNER_TRANSFER_CONFLICT) from exc

    def _fetch_memberships(self, conn, member_id: UUID) -> list[DashboardUserMembership]:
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
        return [self._membership_from_row(row) for row in rows]

    def _fetch_memberships_for_members(
        self,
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
            grouped.setdefault(row["member_id"], []).append(self._membership_from_row(row))
        return grouped

    def _fetch_membership(
        self,
        conn,
        membership_id: UUID,
    ) -> DashboardUserMembership | None:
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
        return self._membership_from_row(row)

    @staticmethod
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

    def _member_exists(self, conn, member_id: UUID) -> bool:
        return conn.execute(select(literal(1)).where(MemberRow.id == member_id)).first() is not None

    def _ensure_member_not_last_owner(self, conn, member_id: UUID) -> None:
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

    def _ensure_membership_not_last_owner(self, conn, membership_id: UUID) -> None:
        # 위와 같은 불변식을 '특정 소속 행' 기준으로 검사(회원 단위가 아닌 membership 단위 변경 경로용).
        # `_ensure_member_not_last_owner`와 두 곳이 다르다:
        #   ① 바깥 대상 — 저쪽은 member_id로 그 회원이 owner인 매장 전부를 스캔, 이쪽은 target.id로
        #      특정 membership 한 행만 본다(무엇을 검사하는가의 구조적 차이).
        #   ② 잔여 exclusion — 저쪽 `remaining_owner.member_id != member_id`, 이쪽 `!= target.id`.
        # (부수: 저쪽엔 .limit(1)이 있고 이쪽엔 없으나 동작 무해.)
        target = aliased(MembershipRow, name="target")
        remaining_owner = aliased(MembershipRow, name="remaining_owner")
        remaining_member = aliased(MemberRow, name="remaining_member")
        remaining = (
            select(literal(1))
            .select_from(remaining_owner)
            .join(remaining_member, remaining_member.id == remaining_owner.member_id)
            .where(
                remaining_owner.store_id == target.store_id,
                remaining_owner.id != target.id,
                remaining_owner.store_role == "owner",
                remaining_owner.status == "active",
                remaining_member.status == "active",
                remaining_member.withdrawn_at.is_(None),
            )
        )
        row = (
            conn.execute(
                select(target.store_id).where(
                    target.id == membership_id,
                    target.store_role == "owner",
                    target.status == "active",
                    ~remaining.exists(),
                )
            )
            .mappings()
            .first()
        )
        if row is not None:
            raise AppException(DashboardErrorCode.DASHBOARD_LAST_OWNER_FORBIDDEN)

    def _ensure_member_and_store_connectable(
        self,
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

    def _ensure_no_active_membership_in_other_store(
        self,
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

    def _lock_membership(self, conn, member_id: UUID, membership_id: UUID):
        # membership_id와 member_id를 함께 조건에 넣어, 남의 소속을 오조작하는 것을 원천 차단하면서 잠금.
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
                    MembershipRow.id == membership_id,
                    MembershipRow.member_id == member_id,
                )
                .with_for_update()
            )
            .mappings()
            .first()
        )

    def _lock_member_store_membership(self, conn, member_id: UUID, store_id: UUID):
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

    def _create_or_reactivate_membership_in_tx(
        self,
        conn,
        *,
        member_id: UUID,
        store_id: UUID,
        store_role: DashboardMembershipRole,
    ) -> DashboardUserMembership:
        # 트랜잭션을 여는 게 아니라 '이미 열린 conn'을 받는 내부 헬퍼 → create_user/transfer 등과 원자적으로 합성 가능.
        self._ensure_member_and_store_connectable(
            conn,
            member_id=member_id,
            store_id=store_id,
        )
        existing = self._lock_member_store_membership(conn, member_id, store_id)
        # 이미 active인 소속이 있으면 멱등 처리하되, 요청 role이 기존과 다르면 충돌로 거부.
        if existing is not None and existing["status"] == "active":
            if existing["store_role"] != store_role:
                raise AppException(DashboardErrorCode.DASHBOARD_ACTIVE_MEMBERSHIP_ROLE_CONFLICT)
            membership = self._fetch_membership(conn, existing["id"])
            assert membership is not None
            return membership

        self._ensure_no_active_membership_in_other_store(conn, member_id, store_id)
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
        membership = self._fetch_membership(conn, membership_id)
        assert membership is not None
        return membership
