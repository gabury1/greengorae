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
            rows = conn.execute(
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
            ).mappings().all()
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
                    current_email = (current["email"] or "").strip().lower()
                    if current["oauth_subject"] == f"pending:{current_email}":
                        pending_subject = f"pending:{new_email.strip().lower()}"
                requested_status = update_fields.get("status")
                if requested_status == "suspended" and current["status"] != "suspended":
                    self._ensure_member_not_last_owner(conn, member_id)

                assignments = []
                params = {"member_id": member_id}
                for key, value in update_fields.items():
                    assignments.append(f"{key} = :{key}")
                    params[key] = value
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
                if row["store_role"] == "owner" and row["status"] == "active":
                    if new_role != "owner" or new_status != "active":
                        self._ensure_membership_not_last_owner(conn, membership_id)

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
        row = conn.execute(
            text(
                """
                select id, email, name, phone, oauth_provider, oauth_subject, is_platform_admin, status,
                       withdrawn_at, created_at, updated_at
                from members
                where id = :member_id
                """
            ),
            {"member_id": member_id},
        ).mappings().first()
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
        oauth_subject = row["oauth_subject"]
        if isinstance(oauth_subject, str) and oauth_subject.startswith("pending:"):
            return None
        return row["oauth_provider"]

    def _fetch_memberships(self, conn, member_id: UUID) -> list[DashboardUserMembership]:
        rows = conn.execute(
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
        ).mappings().all()
        return [self._membership_from_row(row) for row in rows]

    def _fetch_memberships_for_members(
        self,
        conn,
        member_ids: list[UUID],
    ) -> dict[UUID, list[DashboardUserMembership]]:
        if not member_ids:
            return {}
        rows = conn.execute(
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
        ).mappings().all()
        grouped: dict[UUID, list[DashboardUserMembership]] = {member_id: [] for member_id in member_ids}
        for row in rows:
            grouped.setdefault(row["member_id"], []).append(self._membership_from_row(row))
        return grouped

    def _fetch_membership(self, conn, membership_id: UUID) -> DashboardUserMembership | None:
        row = conn.execute(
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
        ).mappings().first()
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
        return conn.execute(
            text(
                """
                select id, email, status, withdrawn_at, oauth_provider, oauth_subject
                from members
                where id = :member_id
                for update
                """
            ),
            {"member_id": member_id},
        ).mappings().first()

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
        conn.execute(
            text("select pg_advisory_xact_lock(hashtext(lower(:email)))"),
            {"email": email.strip()},
        )

    def _ensure_member_not_last_owner(self, conn, member_id: UUID) -> None:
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
        row = conn.execute(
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
        ).mappings().first()
        if row is not None:
            raise AppException(DashboardErrorCode.DASHBOARD_LAST_OWNER_FORBIDDEN)

    def _ensure_member_and_store_connectable(self, conn, *, member_id: UUID, store_id: UUID) -> None:
        member = conn.execute(
            text(
                """
                select status, withdrawn_at
                from members
                where id = :member_id
                for update
                """
            ),
            {"member_id": member_id},
        ).mappings().first()
        if member is None or member["status"] != "active" or member["withdrawn_at"] is not None:
            raise AppException(DashboardErrorCode.DASHBOARD_USER_NOT_FOUND)
        store = conn.execute(
            text("select status from stores where id = :store_id for update"),
            {"store_id": store_id},
        ).mappings().first()
        if store is None:
            raise AppException(DashboardErrorCode.STORE_NOT_FOUND)
        if store["status"] not in ("ACTIVE", "ONBOARDING"):
            raise AppException(DashboardErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT)

    def _ensure_no_active_membership_in_other_store(
        self,
        conn,
        member_id: UUID,
        store_id: UUID,
    ) -> None:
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
        return conn.execute(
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
        ).mappings().first()

    def _lock_member_store_membership(self, conn, member_id: UUID, store_id: UUID):
        return conn.execute(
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
        ).mappings().first()

    def _create_or_reactivate_membership_in_tx(
        self,
        conn,
        *,
        member_id: UUID,
        store_id: UUID,
        store_role: DashboardMembershipRole,
    ) -> DashboardUserMembership:
        self._ensure_member_and_store_connectable(conn, member_id=member_id, store_id=store_id)
        existing = self._lock_member_store_membership(conn, member_id, store_id)
        if existing is not None and existing["status"] == "active":
            if existing["store_role"] != store_role:
                raise AppException(DashboardErrorCode.DASHBOARD_ACTIVE_MEMBERSHIP_ROLE_CONFLICT)
            membership = self._fetch_membership(conn, existing["id"])
            assert membership is not None
            return membership

        self._ensure_no_active_membership_in_other_store(conn, member_id, store_id)
        if existing is not None:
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
