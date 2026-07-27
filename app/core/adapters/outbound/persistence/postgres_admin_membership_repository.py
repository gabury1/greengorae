"""Postgres 구현 — 멤버십·점주 소유권 저장소 어댑터.

멤버십 조회/부여·재활성/변경/아카이브와 점주 이관을 ORM(SQLAlchemy select/insert/update)
구문으로 구현한다. "마지막 owner" 보호, "한 회원은 한 매장에만 active" 불변식을 트랜잭션
내에서 강제한다. 회원 조회/생성/방어에 필요한 멤버십 헬퍼(조회·생성·마지막 owner 방어)는
`membership_helpers` 공유 모듈의 함수로 뽑혀 있다 — 회원 CRUD 어댑터
(PostgresAdminUserRepository)도 같은 모듈을 import해서 쓴다(저장소끼리는 서로 모른다).

container 소유의 단일 `sessionmaker`를 주입받는다(store/device 저장소와 동형) — `write_tx()`로
연 `Session`을 `membership_helpers`의 `session` 매개변수에 그대로 넘긴다(그쪽 계약도 Session,
Connection이 아니다 — Core `select()`/`insert()`/`update()` 표현식은 `Session.execute()`에서도
동일하게 동작해 재사용이 가능할 뿐이다). 마지막-owner 방어(이 파일에 남은 `_ensure_membership_not_last_owner`,
membership_id 기준)는 상관 `not exists` + 자기조인이라 `aliased()`로 같은 테이블을 두 번
참조하고, 서브쿼리를 `select_from(alias).join(other_alias, on)`으로 짠다(`aliased.__table__.join()`은
missing FROM-clause로 죽는다).

DB 제약 위반(IntegrityError)·"마지막 owner" 불변식 위반·빈 payload는
`AppException(MemberErrorCode.*)`를 이 저장소가 직접 던진다(전용 도메인 예외 타입을 거치지
않는다) — member/membership 도메인이 소유하는 실패라 저장소가 직접 실어도 무방하다. HTTP로의
실제 번역은 여전히 어댑터 경계(`app.common.error.error_handler`) 한 곳의 몫이다(Exception 부품 §7).
"""

from uuid import UUID

from sqlalchemy import func, insert, literal, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased, sessionmaker
from uuid6 import uuid7

from app.common.error import AppException, MemberErrorCode
from app.core.adapters.outbound.persistence import membership_helpers
from app.core.adapters.outbound.persistence.orm.member import MemberRow, MembershipRow
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.services.member import membership_rules_service
from app.core.ports.repositories.admin_repository import (
    DashboardMembershipRole,
    DashboardOwnerTransfer,
    DashboardUserMembership,
)


class PostgresAdminMembershipRepository:
    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def list_memberships(self, member_id: UUID) -> list[DashboardUserMembership] | None:
        with self.session_factory() as session:
            # 회원 부재와 "소속 없음(빈 리스트)"을 구분하기 위해 존재 여부를 먼저 확인(None vs []).
            if self._member_exists(session, member_id) is False:
                return None
            return membership_helpers.fetch_memberships(session, member_id)

    def create_or_reactivate_membership(
        self,
        *,
        member_id: UUID,
        store_id: UUID,
        store_role: DashboardMembershipRole,
    ) -> DashboardUserMembership:
        try:
            with write_tx(self.session_factory) as session:
                membership = membership_helpers.create_or_reactivate_membership_in_tx(
                    session,
                    member_id=member_id,
                    store_id=store_id,
                    store_role=store_role,
                )
            return membership
        except IntegrityError as exc:
            raise AppException(MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT) from exc

    def update_membership(
        self,
        *,
        member_id: UUID,
        membership_id: UUID,
        fields: dict,
    ) -> DashboardUserMembership | None:
        if not fields:
            raise AppException(MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD)
        try:
            with write_tx(self.session_factory) as session:
                row = self._lock_membership(session, member_id, membership_id)
                if row is None:
                    return None
                new_role = fields.get("store_role", row["store_role"])
                new_status = fields.get("status", row["status"])
                # 활성 owner에서 벗어나는(강등 또는 비활성) 변경이면 마지막 owner 방어.
                if row["store_role"] == "owner" and row["status"] == "active":
                    if new_role != "owner" or new_status != "active":
                        self._ensure_membership_not_last_owner(session, membership_id)

                # 비활성→active 재활성화 시에만 연결 가능성/타 매장 중복 active 불변식 검증.
                if new_status == "active" and row["status"] != "active":
                    membership_helpers.ensure_member_and_store_connectable(
                        session,
                        member_id=member_id,
                        store_id=row["store_id"],
                    )
                    membership_helpers.ensure_no_active_membership_in_other_store(
                        session,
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
                    session.execute(
                        update(MembershipRow).where(MembershipRow.id == membership_id).values(**values)
                    )
                membership = membership_helpers.fetch_membership(session, membership_id)
            return membership
        except IntegrityError as exc:
            raise AppException(MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT) from exc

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
            with write_tx(self.session_factory) as session:
                membership_helpers.ensure_member_and_store_connectable(
                    session,
                    member_id=member_id,
                    store_id=store_id,
                )
                membership_helpers.ensure_no_active_membership_in_other_store(
                    session,
                    member_id,
                    store_id,
                )

                # 대상 회원의 해당 매장 소속이 이미 있으면 owner로 승격, 없으면 새로 삽입(upsert 성격).
                target_row = membership_helpers.lock_member_store_membership(session, member_id, store_id)
                if target_row is None:
                    target_id = uuid7()
                    session.execute(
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
                    session.execute(
                        update(MembershipRow)
                        .where(MembershipRow.id == target_id)
                        .values(
                            store_role="owner",
                            status="active",
                            updated_at=func.now(),
                        )
                    )

                owner = membership_helpers.fetch_membership(session, target_id)
            assert owner is not None
            return DashboardOwnerTransfer(
                store_id=store_id,
                owner=owner,
                # 기존 owner 강등은 이 연산 범위 밖(스키마상 다중 owner 허용) → previous_owner는 표기하지 않음.
                previous_owner=None,
            )
        except IntegrityError as exc:
            raise AppException(MemberErrorCode.DASHBOARD_OWNER_TRANSFER_CONFLICT) from exc

    def _member_exists(self, session, member_id: UUID) -> bool:
        return session.execute(select(literal(1)).where(MemberRow.id == member_id)).first() is not None

    def _ensure_membership_not_last_owner(self, session, membership_id: UUID) -> None:
        # membership_helpers._fetch_has_last_owner_conflict와 같은 불변식을 '특정 소속 행' 기준으로
        # 조회한다(회원 단위가 아닌 membership 단위 변경 경로용). 두 곳이 다르다:
        #   ① 바깥 대상 — 저쪽은 member_id로 그 회원이 owner인 매장 전부를 스캔, 이쪽은 target.id로
        #      특정 membership 한 행만 본다(무엇을 검사하는가의 구조적 차이).
        #   ② 잔여 exclusion — 저쪽 `remaining_owner.member_id != member_id`, 이쪽 `!= target.id`.
        # (부수: 저쪽엔 .limit(1)이 있고 이쪽엔 없으나 동작 무해.)
        # 판정(남은 owner 0명이면 금지)은 membership_rules_service로 위임 — 두 조회 경로가 같은
        # 순수 함수를 공유해, "찾았으면 던진다"를 두 곳에 따로 두지 않는다.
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
            session.execute(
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
        membership_rules_service.ensure_not_last_owner(has_no_remaining_active_owner=row is not None)

    def _lock_membership(self, session, member_id: UUID, membership_id: UUID):
        # membership_id와 member_id를 함께 조건에 넣어, 남의 소속을 오조작하는 것을 원천 차단하면서 잠금.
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
                    MembershipRow.id == membership_id,
                    MembershipRow.member_id == member_id,
                )
                .with_for_update()
            )
            .mappings()
            .first()
        )
