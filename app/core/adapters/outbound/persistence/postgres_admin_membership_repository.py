"""Postgres 구현 — 멤버십·점주 소유권 저장소 어댑터.

멤버십 조회/부여·재활성/변경/아카이브와 점주 이관을 raw SQL로 구현한다. "마지막 owner" 보호,
"한 회원은 한 매장에만 active" 불변식을 트랜잭션 내에서 강제한다. 회원 CRUD 어댑터
(PostgresAdminUserRepository)가 초기 멤버십 동봉 생성·회원 소속 목록 조립을 위해 이 어댑터의
멤버십 헬퍼를 주입받아 재사용한다.
"""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from uuid6 import uuid7

from app.common.error import AppException, DashboardErrorCode
from app.core.ports.repositories.admin_repository import (
    DashboardMembershipRole,
    DashboardOwnerTransfer,
    DashboardUserMembership,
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
                assignments = []
                params = {"membership_id": membership_id}
                for key in ("store_role", "status"):
                    if key in fields:
                        assignments.append(f"{key} = :{key}")
                        params[key] = fields[key]
                if assignments:
                    conn.execute(
                        text(
                            f"""
                            update memberships
                            set {", ".join(assignments)}, updated_at = now()
                            where id = :membership_id
                            """
                        ),
                        params,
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
                        text(
                            """
                            insert into memberships (id, member_id, store_id, store_role, status)
                            values (:id, :member_id, :store_id, 'owner', 'active')
                            """
                        ),
                        {"id": target_id, "member_id": member_id, "store_id": store_id},
                    )
                else:
                    target_id = target_row["id"]
                    conn.execute(
                        text(
                            """
                            update memberships
                            set store_role = 'owner',
                                status = 'active',
                                updated_at = now()
                            where id = :membership_id
                            """
                        ),
                        {"membership_id": target_id},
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
                text(
                    """
                select ms.id, ms.member_id, ms.store_id, s.name as store_name,
                       s.status as store_status, ms.store_role, ms.status,
                       ms.created_at, ms.updated_at
                from memberships ms
                join stores s on s.id = ms.store_id
                where ms.member_id = :member_id
                order by ms.status asc, ms.created_at desc, ms.id desc
                """
                ),
                {"member_id": member_id},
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
        # 목록 조회의 N+1 방지용 배치 로더: any(:member_ids)로 한 방에 긁어 member_id별로 그룹핑.
        rows = (
            conn.execute(
                text(
                    """
                select ms.id, ms.member_id, ms.store_id, s.name as store_name,
                       s.status as store_status, ms.store_role, ms.status,
                       ms.created_at, ms.updated_at
                from memberships ms
                join stores s on s.id = ms.store_id
                where ms.member_id = any(:member_ids)
                order by ms.member_id, ms.status asc, ms.created_at desc, ms.id desc
                """
                ),
                {"member_ids": member_ids},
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
                text(
                    """
                select ms.id, ms.member_id, ms.store_id, s.name as store_name,
                       s.status as store_status, ms.store_role, ms.status,
                       ms.created_at, ms.updated_at
                from memberships ms
                join stores s on s.id = ms.store_id
                where ms.id = :membership_id
                """
                ),
                {"membership_id": membership_id},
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
        return (
            conn.execute(
                text("select 1 from members where id = :member_id"),
                {"member_id": member_id},
            ).first()
            is not None
        )

    def _ensure_member_not_last_owner(self, conn, member_id: UUID) -> None:
        # 이 회원이 어느 매장에서든 '마지막 남은 활성 owner'라면 정지/강등 불가.
        # not exists 서브쿼리로 '이 회원 외에 살아있는 active owner가 하나도 없는' 매장이 있는지 탐지.
        row = conn.execute(
            text(
                """
                select owner_membership.store_id
                from memberships owner_membership
                where owner_membership.member_id = :member_id
                  and owner_membership.store_role = 'owner'
                  and owner_membership.status = 'active'
                  and not exists (
                      select 1
                      from memberships remaining_owner
                      join members remaining_member on remaining_member.id = remaining_owner.member_id
                      where remaining_owner.store_id = owner_membership.store_id
                        and remaining_owner.member_id <> :member_id
                        and remaining_owner.store_role = 'owner'
                        and remaining_owner.status = 'active'
                        and remaining_member.status = 'active'
                        and remaining_member.withdrawn_at is null
                  )
                limit 1
                """
            ),
            {"member_id": member_id},
        ).first()
        if row is not None:
            raise AppException(DashboardErrorCode.DASHBOARD_LAST_OWNER_FORBIDDEN)

    def _ensure_membership_not_last_owner(self, conn, membership_id: UUID) -> None:
        # 위와 같은 불변식을 '특정 소속 행' 기준으로 검사(회원 단위가 아닌 membership 단위 변경 경로용).
        row = (
            conn.execute(
                text(
                    """
                select target.store_id
                from memberships target
                where target.id = :membership_id
                  and target.store_role = 'owner'
                  and target.status = 'active'
                  and not exists (
                      select 1
                      from memberships remaining_owner
                      join members remaining_member on remaining_member.id = remaining_owner.member_id
                      where remaining_owner.store_id = target.store_id
                        and remaining_owner.id <> target.id
                        and remaining_owner.store_role = 'owner'
                        and remaining_owner.status = 'active'
                        and remaining_member.status = 'active'
                        and remaining_member.withdrawn_at is null
                  )
                """
                ),
                {"membership_id": membership_id},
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
                text(
                    """
                select status, withdrawn_at
                from members
                where id = :member_id
                for update
                """
                ),
                {"member_id": member_id},
            )
            .mappings()
            .first()
        )
        if member is None or member["status"] != "active" or member["withdrawn_at"] is not None:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_NOT_FOUND)
        store = (
            conn.execute(
                text("select status from stores where id = :store_id for update"),
                {"store_id": store_id},
            )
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
            text(
                """
                select 1
                from memberships
                where member_id = :member_id
                  and store_id <> :store_id
                  and status = 'active'
                limit 1
                """
            ),
            {"member_id": member_id, "store_id": store_id},
        ).first()
        if row is not None:
            raise AppException(DashboardErrorCode.DASHBOARD_MEMBER_ALREADY_ACTIVE_IN_STORE)

    def _lock_membership(self, conn, member_id: UUID, membership_id: UUID):
        # membership_id와 member_id를 함께 조건에 넣어, 남의 소속을 오조작하는 것을 원천 차단하면서 잠금.
        return (
            conn.execute(
                text(
                    """
                select id, member_id, store_id, store_role, status
                from memberships
                where id = :membership_id
                  and member_id = :member_id
                for update
                """
                ),
                {"membership_id": membership_id, "member_id": member_id},
            )
            .mappings()
            .first()
        )

    def _lock_member_store_membership(self, conn, member_id: UUID, store_id: UUID):
        return (
            conn.execute(
                text(
                    """
                select id, member_id, store_id, store_role, status
                from memberships
                where member_id = :member_id
                  and store_id = :store_id
                for update
                """
                ),
                {"member_id": member_id, "store_id": store_id},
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
                text(
                    """
                    update memberships
                    set store_role = :store_role,
                        status = 'active',
                        updated_at = now()
                    where id = :membership_id
                    """
                ),
                {"membership_id": membership_id, "store_role": store_role},
            )
        else:
            membership_id = uuid7()
            conn.execute(
                text(
                    """
                    insert into memberships (id, member_id, store_id, store_role, status)
                    values (:id, :member_id, :store_id, :store_role, 'active')
                    """
                ),
                {
                    "id": membership_id,
                    "member_id": member_id,
                    "store_id": store_id,
                    "store_role": store_role,
                },
            )
        membership = self._fetch_membership(conn, membership_id)
        assert membership is not None
        return membership
