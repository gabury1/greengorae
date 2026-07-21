# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Outbound(driven)   [폴더: adapters/outbound/persistence]
# 왜 이 레이어인가: dashboard_user_repository 포트가 정의한 계약(list/get/create/update/
#   suspend user, membership CRUD, owner transfer)을 실제 Postgres(SQLAlchemy Engine + raw SQL)로
#   '구현'한다. 자체 비즈니스 규칙을 정하는 게 아니라, 도메인이 요구한 저장·조회·상태전이 요청을
#   인프라(DB 트랜잭션·advisory lock·SELECT FOR UPDATE)로 번역하는 안→바깥 나가는 문이다.
# 의존 규칙: adapters → ports/domain 방향만 허용. 포트가 정의한 타입/DTO에 의존하고 그 계약을 만족시킬 것.
#   application·inbound 어댑터를 역참조하면 안 됨. DB 세부(SQL·SQLAlchemy)는 이 레이어에 갇혀야 함.
# 경계 점검: ✅ import는 sqlalchemy·uuid6(인프라), app.common.error(크로스커팅),
#   app.core.ports.dashboard_user_repository(구현 대상 포트의 계약 타입)뿐 —
#   application/inbound/도메인서비스를 역참조하지 않고, 반환은 전부 포트 DTO(DashboardUser 등)라 계약을 정직히 만족.
# ═══════════════════════════════════════════════════════
"""Postgres 구현 — Dashboard 회원(member)·소속(membership) 저장소 어댑터.

목적: `app.core.ports.dashboard_user_repository`가 선언한 저장소 포트를 SQLAlchemy Engine과
raw SQL로 구현한다. 대시보드 관리자용 회원 관리 유스케이스(조회/생성/수정/정지, 소속 부여·
변경·아카이브, 점주 이관)의 영속성 담당.

핵심 책임:
- 파괴적으로 보이는 연산(정지·아카이브)을 물리 삭제가 아닌 상태전이로 처리(TG-194 스키마 유지).
- 동시성 안전: 이메일 유일성은 advisory lock + 검사, 회원/소속 갱신은 SELECT FOR UPDATE로 직렬화.
- "마지막 owner" 보호, "한 회원은 한 매장에만 active" 등 무결성 불변식을 트랜잭션 내에서 강제.

주요 협력자: 포트가 정의한 DTO들(DashboardUser/DashboardUserMembership/DashboardOwnerTransfer 등),
app.common.error(AppException/DashboardErrorCode), 외부 인프라는 Postgres(SQLAlchemy).
"""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from uuid6 import uuid7

from app.common.error import AppException, DashboardErrorCode
from app.core.ports.dashboard_user_repository import (
    DashboardInitialMembership,
    DashboardMembershipRole,
    DashboardMemberStatus,
    DashboardOwnerTransfer,
    DashboardUser,
    DashboardUserList,
    DashboardUserMembership,
)


class PostgresDashboardUserRepository:
    """Dashboard member/membership repository.

    TG-194 deliberately keeps the existing schema. All destructive-looking
    operations are state transitions in this adapter, not physical deletes.
    """

    def __init__(self, engine: Engine):
        self.engine = engine

    def list_users(
        self,
        *,
        query: str | None = None,
        status: DashboardMemberStatus | None = None,
        store_id: UUID | None = None,
        limit: int = 50,
    ) -> DashboardUserList:
        where, params = self._list_filters(query=query, status=status, store_id=store_id)
        params["limit"] = limit
        with self.engine.connect() as conn:
            total = conn.execute(
                text(f"select count(*) from members m {where}"),
                params,
            ).scalar_one()
            rows = (
                conn.execute(
                    text(
                        f"""
                    select m.id, m.email, m.name, m.phone, m.oauth_provider, m.oauth_subject, m.is_platform_admin,
                           m.status, m.withdrawn_at, m.created_at, m.updated_at
                    from members m
                    {where}
                    order by m.created_at desc, m.id desc
                    limit :limit
                    """
                    ),
                    params,
                )
                .mappings()
                .all()
            )
            # N+1 회피: 페이지의 회원 id를 한 번에 모아 소속을 배치 조회한 뒤 매핑.
            memberships = self._fetch_memberships_for_members(conn, [row["id"] for row in rows])
            items = [self._user_from_row(row, memberships.get(row["id"], [])) for row in rows]
        return DashboardUserList(items=items, total=int(total))

    def get_user(self, member_id: UUID) -> DashboardUser | None:
        with self.engine.connect() as conn:
            return self._fetch_user(conn, member_id)

    def create_user(
        self,
        *,
        email: str,
        name: str,
        phone: str | None,
        is_platform_admin: bool,
        membership: DashboardInitialMembership | None = None,
    ) -> DashboardUser:
        member_id = uuid7()
        with self.engine.begin() as conn:
            # 이메일 유일성은 DB 제약만으로 부족(대소문자/withdrawn 제외 규칙) → 같은 이메일 경합을
            # advisory lock으로 직렬화한 뒤 검사해 경쟁 조건(두 요청 동시 통과)을 막는다.
            self._lock_email_key(conn, email)
            self._ensure_email_available(conn, email)
            try:
                conn.execute(
                    text(
                        """
                        insert into members (
                            id, email, name, phone, oauth_provider, oauth_subject,
                            is_platform_admin, status, withdrawn_at
                        )
                        values (
                            :id, :email, :name, :phone, 'google', :subject,
                            :is_platform_admin, 'active', null
                        )
                        """
                    ),
                    {
                        "id": member_id,
                        "email": email,
                        "name": name,
                        "phone": phone,
                        # 아직 OAuth 로그인 전인 관리자 생성 계정: subject를 'pending:<email>'로 표시해
                        # 실제 인증 완료 전임을 나타냄(공개 응답에선 provider를 숨김 처리, _public_oauth_provider 참고).
                        "subject": f"pending:{email}",
                        "is_platform_admin": is_platform_admin,
                    },
                )
            except IntegrityError as exc:
                raise AppException(DashboardErrorCode.DASHBOARD_USER_EMAIL_TAKEN) from exc
            if membership is not None:
                try:
                    self._create_or_reactivate_membership_in_tx(
                        conn,
                        member_id=member_id,
                        store_id=membership.store_id,
                        store_role=membership.store_role,
                    )
                except IntegrityError as exc:
                    raise AppException(DashboardErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT) from exc
            user = self._fetch_user(conn, member_id)
        assert user is not None
        return user

    def update_user(self, member_id: UUID, fields: dict) -> DashboardUser | None:
        if not fields:
            raise AppException(DashboardErrorCode.DASHBOARD_INVALID_USER_PAYLOAD)

        # 화이트리스트로 갱신 가능 컬럼을 제한 → 임의 필드 주입 차단. 필터 후 빈 payload면 무의미한 UPDATE 방지.
        allowed = {"email", "name", "phone", "is_platform_admin", "status"}
        update_fields = {k: v for k, v in fields.items() if k in allowed}
        if not update_fields:
            raise AppException(DashboardErrorCode.DASHBOARD_INVALID_USER_PAYLOAD)

        try:
            with self.engine.begin() as conn:
                current = self._lock_member(conn, member_id)
                if current is None:
                    return None
                pending_subject = None
                if "email" in update_fields and update_fields["email"] != current["email"]:
                    new_email = update_fields["email"]
                    self._lock_email_key(conn, new_email)
                    self._ensure_email_available(conn, new_email, exclude_member_id=member_id)
                    # 아직 OAuth 미완료(pending) 계정이면 이메일 변경 시 pending subject도 새 이메일로 동기화.
                    current_email = (current["email"] or "").strip().lower()
                    if current["oauth_subject"] == f"pending:{current_email}":
                        pending_subject = f"pending:{new_email.strip().lower()}"
                requested_status = update_fields.get("status")
                # active→suspended 전이 시에만 마지막 owner 정지 여부 검증(불필요한 검사 스킵).
                if requested_status == "suspended" and current["status"] != "suspended":
                    self._ensure_member_not_last_owner(conn, member_id)

                assignments = []
                params = {"member_id": member_id}
                for key, value in update_fields.items():
                    assignments.append(f"{key} = :{key}")
                    params[key] = value
                # 상태전이에 따라 withdrawn_at 동기화: active면 해제, suspended면 최초 정지시각 보존(coalesce).
                if requested_status == "active":
                    assignments.append("withdrawn_at = null")
                elif requested_status == "suspended":
                    assignments.append("withdrawn_at = coalesce(withdrawn_at, now())")
                if pending_subject is not None:
                    assignments.append("oauth_subject = :oauth_subject")
                    params["oauth_subject"] = pending_subject
                conn.execute(
                    text(
                        f"""
                        update members
                        set {", ".join(assignments)}, updated_at = now()
                        where id = :member_id
                        """
                    ),
                    params,
                )
                user = self._fetch_user(conn, member_id)
            return user
        except IntegrityError as exc:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_EMAIL_TAKEN) from exc

    def suspend_user(self, member_id: UUID) -> DashboardUser | None:
        with self.engine.begin() as conn:
            current = self._lock_member(conn, member_id)
            if current is None:
                return None
            # 물리 삭제가 아닌 상태전이. 매장에 owner가 없어지는 걸 막기 위해 마지막 owner면 거부.
            self._ensure_member_not_last_owner(conn, member_id)
            conn.execute(
                text(
                    """
                    update members
                    set status = 'suspended',
                        withdrawn_at = coalesce(withdrawn_at, now()),
                        updated_at = now()
                    where id = :member_id
                    """
                ),
                {"member_id": member_id},
            )
            user = self._fetch_user(conn, member_id)
        return user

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
                    self._ensure_no_active_membership_in_other_store(conn, member_id, row["store_id"])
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
                self._ensure_no_active_membership_in_other_store(conn, member_id, store_id)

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

    def _list_filters(
        self,
        *,
        query: str | None,
        status: DashboardMemberStatus | None,
        store_id: UUID | None,
    ) -> tuple[str, dict]:
        # 동적 WHERE 조립: 값 바인딩은 파라미터로만(문자열 보간은 절 구조에만) → SQL 인젝션 회피.
        clauses = []
        params: dict = {}
        if query:
            clauses.append(
                """
                (
                    lower(coalesce(m.email, '')) like :query
                    or lower(m.name) like :query
                    or lower(coalesce(m.phone, '')) like :query
                )
                """
            )
            params["query"] = f"%{query.strip().lower()}%"
        if status:
            clauses.append("m.status = :status")
            params["status"] = status
        if store_id:
            # 매장 필터는 '그 매장에 active 소속이 존재'로 해석(EXISTS).
            clauses.append(
                """
                exists (
                    select 1 from memberships ms
                    where ms.member_id = m.id
                      and ms.store_id = :store_id
                      and ms.status = 'active'
                )
                """
            )
            params["store_id"] = store_id
        where = f"where {' and '.join(clauses)}" if clauses else ""
        return where, params

    def _fetch_user(self, conn, member_id: UUID) -> DashboardUser | None:
        row = (
            conn.execute(
                text(
                    """
                select id, email, name, phone, oauth_provider, oauth_subject, is_platform_admin, status,
                       withdrawn_at, created_at, updated_at
                from members
                where id = :member_id
                """
                ),
                {"member_id": member_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        return self._user_from_row_with_conn(conn, row)

    def _user_from_row(self, row, memberships: list[DashboardUserMembership]) -> DashboardUser:
        return DashboardUser(
            id=row["id"],
            email=row["email"],
            name=row["name"],
            phone=row["phone"],
            oauth_provider=self._public_oauth_provider(row),
            is_platform_admin=bool(row["is_platform_admin"]),
            status=row["status"],
            withdrawn_at=row["withdrawn_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            memberships=memberships,
        )

    def _user_from_row_with_conn(self, conn, row) -> DashboardUser:
        return self._user_from_row(row, self._fetch_memberships(conn, row["id"]))

    @staticmethod
    def _public_oauth_provider(row) -> str | None:
        # pending: 계정은 아직 실제 OAuth 연결 전이므로 provider를 노출하지 않음(외부에 '연결됨'으로 오인 방지).
        oauth_subject = row["oauth_subject"]
        if isinstance(oauth_subject, str) and oauth_subject.startswith("pending:"):
            return None
        return row["oauth_provider"]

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

    def _fetch_membership(self, conn, membership_id: UUID) -> DashboardUserMembership | None:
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

    def _lock_member(self, conn, member_id: UUID):
        # for update: 회원 수정/정지 트랜잭션 동안 동일 행에 대한 경합을 직렬화.
        return (
            conn.execute(
                text(
                    """
                select id, email, status, withdrawn_at, oauth_provider, oauth_subject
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

    def _member_exists(self, conn, member_id: UUID) -> bool:
        return (
            conn.execute(
                text("select 1 from members where id = :member_id"),
                {"member_id": member_id},
            ).first()
            is not None
        )

    def _ensure_email_available(
        self,
        conn,
        email: str,
        exclude_member_id: UUID | None = None,
    ) -> None:
        # withdrawn(탈퇴)된 회원의 이메일은 재사용 허용 → withdrawn_at is null 인 것만 충돌로 간주.
        # 자기 자신 수정 시 자기 행은 제외(exclude_member_id).
        params = {"email": email}
        exclude = ""
        if exclude_member_id is not None:
            exclude = "and id <> :exclude_member_id"
            params["exclude_member_id"] = exclude_member_id
        exists = conn.execute(
            text(
                f"""
                select 1
                from members
                where lower(email) = :email
                  and withdrawn_at is null
                  {exclude}
                limit 1
                """
            ),
            params,
        ).first()
        if exists is not None:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_EMAIL_TAKEN)

    def _lock_email_key(self, conn, email: str) -> None:
        # 트랜잭션 범위 advisory lock: 같은 이메일 문자열을 hashtext로 키화해, DB 유니크 제약이
        # 못 잡는 "동시 삽입 경쟁"을 애플리케이션 레벨에서 직렬화(검사+삽입을 원자적으로 만듦).
        conn.execute(
            text("select pg_advisory_xact_lock(hashtext(lower(:email)))"),
            {"email": email.strip()},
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

    def _ensure_member_and_store_connectable(self, conn, *, member_id: UUID, store_id: UUID) -> None:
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
        self._ensure_member_and_store_connectable(conn, member_id=member_id, store_id=store_id)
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
