"""Postgres 구현 — 회원(member) CRUD 저장소 어댑터.

회원 조회/생성/수정/정지를 raw SQL로 구현한다. 이메일 유일성은 DB 제약이 아니라 advisory
lock + 검사로만 지킨다. 회원의 소속 목록 조립·초기 멤버십 동봉 생성·마지막 owner 정지 방어는
멤버십 어댑터(PostgresAdminMembershipRepository)를 주입받아 그 헬퍼를 같은 트랜잭션 안에서
재사용한다(멤버십 SQL을 복제하지 않는다).
"""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from uuid6 import uuid7

from app.common.error import AppException, DashboardErrorCode
from app.core.adapters.outbound.persistence.postgres_admin_membership_repository import (
    PostgresAdminMembershipRepository,
)
from app.core.ports.repositories.admin_repository import (
    DashboardInitialMembership,
    DashboardMemberStatus,
    DashboardUser,
    DashboardUserList,
    DashboardUserMembership,
)


class PostgresAdminUserRepository:
    def __init__(self, engine: Engine, memberships: PostgresAdminMembershipRepository):
        self.engine = engine
        # 멤버십 헬퍼(_fetch_memberships·_fetch_memberships_for_members·
        # _create_or_reactivate_membership_in_tx·_ensure_member_not_last_owner)를 주입 재사용.
        self._memberships = memberships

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
            memberships = self._memberships._fetch_memberships_for_members(conn, [row["id"] for row in rows])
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
            # 이메일 유일성은 DB가 전혀 강제하지 않는다 — members에 email UNIQUE 인덱스가 없다
            # (`\d members`: pk_members·uq_members_oauth_identity 둘뿐). advisory lock +
            # _ensure_email_available가 유일한 방벽이라, 같은 이메일 경합을 lock으로 직렬화한 뒤
            # 검사해 경쟁 조건(두 요청 동시 통과)을 막는다. 아래 except IntegrityError → EMAIL_TAKEN가
            # 잡는 건 email이 아니라 파생 subject 'pending:<email>'의 uq_members_oauth_identity다.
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
                    self._memberships._create_or_reactivate_membership_in_tx(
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
                    self._ensure_email_available(
                        conn,
                        new_email,
                        exclude_member_id=member_id,
                    )
                    # 아직 OAuth 미완료(pending) 계정이면 이메일 변경 시 pending subject도 새 이메일로 동기화.
                    current_email = (current["email"] or "").strip().lower()
                    if current["oauth_subject"] == f"pending:{current_email}":
                        pending_subject = f"pending:{new_email.strip().lower()}"
                requested_status = update_fields.get("status")
                # active→suspended 전이 시에만 마지막 owner 정지 여부 검증(불필요한 검사 스킵).
                if requested_status == "suspended" and current["status"] != "suspended":
                    self._memberships._ensure_member_not_last_owner(conn, member_id)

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
            self._memberships._ensure_member_not_last_owner(conn, member_id)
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

    def _user_from_row(
        self,
        row,
        memberships: list[DashboardUserMembership],
    ) -> DashboardUser:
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
        return self._user_from_row(row, self._memberships._fetch_memberships(conn, row["id"]))

    @staticmethod
    def _public_oauth_provider(row) -> str | None:
        # pending: 계정은 아직 실제 OAuth 연결 전이므로 provider를 노출하지 않음(외부에 '연결됨'으로 오인 방지).
        oauth_subject = row["oauth_subject"]
        if isinstance(oauth_subject, str) and oauth_subject.startswith("pending:"):
            return None
        return row["oauth_provider"]

    def _lock_member(self, conn, member_id: UUID):
        # for update: 회원 수정/정지 트랜잭션 동안 동일 행에 대한 경합을 직렬화.
        return (
            conn.execute(
                text(
                    """
                select id, email, status, oauth_subject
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
