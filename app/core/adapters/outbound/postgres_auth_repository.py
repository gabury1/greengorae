import hmac
from datetime import datetime
from uuid import UUID

from sqlalchemy import create_engine, text
from uuid6 import uuid7

from app.common.error import AppException, AuthErrorCode
from app.core.ports.auth_repository import (
    AuthMember,
    AuthMembership,
    AuthMembershipContext,
    AuthRefreshToken,
    AuthStore,
)


class PostgresAuthRepository:
    def __init__(self, database_url: str, invite_code_hash_secret: str):
        if not invite_code_hash_secret:
            raise AppException(AuthErrorCode.AUTH_CONFIG_NOT_READY)
        self.engine = create_engine(database_url, pool_pre_ping=True)
        self._invite_code_hash_secret = invite_code_hash_secret

    def find_or_create_member_by_oauth(
        self,
        oauth_provider: str,
        oauth_subject: str,
        email: str | None,
        name: str | None,
    ) -> AuthMember:
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    """
                    insert into members (
                        id, oauth_provider, oauth_subject, email, name
                    )
                    values (
                        :id, :oauth_provider, :oauth_subject, :email, :name
                    )
                    on conflict (oauth_provider, oauth_subject)
                    do update set
                        email = coalesce(excluded.email, members.email),
                        name = coalesce(excluded.name, members.name)
                    returning id, email, name, oauth_provider, status, withdrawn_at
                    """
                ),
                {
                    "id": uuid7(),
                    "oauth_provider": oauth_provider,
                    "oauth_subject": oauth_subject,
                    "email": email,
                    "name": name or "사용자",
                },
            ).mappings().first()
        return self._member(row)

    def find_active_membership_context_by_member_id(
        self,
        member_id: UUID,
    ) -> AuthMembershipContext | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    select
                        m.id as member_id,
                        m.email as member_email,
                        m.name as member_name,
                        m.oauth_provider as member_oauth_provider,
                        m.status as member_status,
                        m.withdrawn_at as member_withdrawn_at,
                        s.id as store_id,
                        s.name as store_name,
                        s.address as store_address,
                        s.status as store_status,
                        mship.id as membership_id,
                        mship.member_id as membership_member_id,
                        mship.store_id as membership_store_id,
                        mship.store_role as membership_store_role,
                        mship.status as membership_status
                    from memberships mship
                    join members m on m.id = mship.member_id
                    join stores s on s.id = mship.store_id
                    where mship.member_id = :member_id
                      and mship.status = 'active'
                      and m.status = 'active'
                      and m.withdrawn_at is null
                    limit 1
                    """
                ),
                {"member_id": member_id},
            ).mappings().first()
        return self._context(row) if row else None

    def find_active_membership_context_by_member_id_and_store_id(
        self,
        member_id: UUID,
        store_id: UUID,
    ) -> AuthMembershipContext | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    select
                        m.id as member_id,
                        m.email as member_email,
                        m.name as member_name,
                        m.oauth_provider as member_oauth_provider,
                        m.status as member_status,
                        m.withdrawn_at as member_withdrawn_at,
                        s.id as store_id,
                        s.name as store_name,
                        s.address as store_address,
                        s.status as store_status,
                        mship.id as membership_id,
                        mship.member_id as membership_member_id,
                        mship.store_id as membership_store_id,
                        mship.store_role as membership_store_role,
                        mship.status as membership_status
                    from memberships mship
                    join members m on m.id = mship.member_id
                    join stores s on s.id = mship.store_id
                    where mship.member_id = :member_id
                      and mship.store_id = :store_id
                      and mship.status = 'active'
                      and m.status = 'active'
                      and m.withdrawn_at is null
                    limit 1
                    """
                ),
                {"member_id": member_id, "store_id": store_id},
            ).mappings().first()
        return self._context(row) if row else None

    def use_invitation_to_create_membership(
        self,
        member_id: UUID,
        invite_code: str,
    ) -> AuthMembershipContext:
        code_hash = self._hash_invite_code(invite_code)
        membership_id = uuid7()
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    """
                    with invitation as (
                        select si.id, si.store_id, si.invite_role
                        from store_invitations si
                        join stores s on s.id = si.store_id
                        join members m on m.id = :member_id
                        where si.code_hash = :code_hash
                          and si.revoked_at is null
                          and si.used_at is null
                          and si.expires_at >= now()
                          and s.status = 'ACTIVE'
                          and m.status = 'active'
                          and m.withdrawn_at is null
                          and not exists (
                              select 1
                              from memberships existing
                              where existing.member_id = :member_id
                                and existing.status = 'active'
                          )
                        for update
                    ),
                    inserted_membership as (
                        insert into memberships (
                            id, member_id, store_id, store_role, status
                        )
                        select
                            :membership_id, :member_id, store_id, invite_role, 'active'
                        from invitation
                        returning id, member_id, store_id, store_role, status
                    ),
                    used_invitation as (
                        update store_invitations
                        set used_at = now()
                        where id in (select id from invitation)
                        returning id
                    )
                    select
                        m.id as member_id,
                        m.email as member_email,
                        m.name as member_name,
                        m.oauth_provider as member_oauth_provider,
                        m.status as member_status,
                        m.withdrawn_at as member_withdrawn_at,
                        s.id as store_id,
                        s.name as store_name,
                        s.address as store_address,
                        s.status as store_status,
                        im.id as membership_id,
                        im.member_id as membership_member_id,
                        im.store_id as membership_store_id,
                        im.store_role as membership_store_role,
                        im.status as membership_status
                    from inserted_membership im
                    join members m on m.id = im.member_id
                    join stores s on s.id = im.store_id
                    """
                ),
                {
                    "code_hash": code_hash,
                    "member_id": member_id,
                    "membership_id": membership_id,
                },
            ).mappings().first()
            if row is None:
                self._raise_invitation_error(conn, code_hash, member_id)
        return self._context(row)

    def create_refresh_token(
        self,
        token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    update refresh_tokens
                    set revoked_at = now()
                    where member_id = :member_id
                      and revoked_at is null
                    """
                ),
                {"member_id": member_id},
            )
            row = conn.execute(
                text(
                    """
                    insert into refresh_tokens (id, member_id, expires_at)
                    values (:id, :member_id, :expires_at)
                    returning id, member_id, expires_at, revoked_at
                    """
                ),
                {"id": token_id, "member_id": member_id, "expires_at": expires_at},
            ).mappings().first()
        return self._refresh_token(row)

    def find_refresh_token(self, token_id: UUID) -> AuthRefreshToken | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    select id, member_id, expires_at, revoked_at
                    from refresh_tokens
                    where id = :id
                    """
                ),
                {"id": token_id},
            ).mappings().first()
        return self._refresh_token(row) if row else None

    def rotate_refresh_token(
        self,
        current_token_id: UUID,
        next_token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken:
        with self.engine.begin() as conn:
            result = conn.execute(
                text(
                    """
                    update refresh_tokens
                    set revoked_at = now()
                    where id = :current_token_id
                      and revoked_at is null
                    """
                ),
                {"current_token_id": current_token_id},
            )
            if result.rowcount != 1:
                raise AppException(AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED)
            row = conn.execute(
                text(
                    """
                    insert into refresh_tokens (id, member_id, expires_at)
                    values (:id, :member_id, :expires_at)
                    returning id, member_id, expires_at, revoked_at
                    """
                ),
                {"id": next_token_id, "member_id": member_id, "expires_at": expires_at},
            ).mappings().first()
        return self._refresh_token(row)

    def revoke_refresh_token(self, token_id: UUID) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    update refresh_tokens
                    set revoked_at = coalesce(revoked_at, now())
                    where id = :id
                    """
                ),
                {"id": token_id},
            )

    def _hash_invite_code(self, invite_code: str) -> str:
        normalized = invite_code.strip().lower()
        return hmac.digest(
            self._invite_code_hash_secret.encode("utf-8"),
            normalized.encode("utf-8"),
            "sha256",
        ).hex()

    def _raise_invitation_error(self, conn, code_hash: str, member_id: UUID) -> None:
        row = conn.execute(
            text(
                """
                select
                    si.expires_at,
                    si.revoked_at,
                    si.used_at,
                    s.status as store_status,
                    m.status as member_status,
                    m.withdrawn_at as member_withdrawn_at
                from store_invitations si
                join stores s on s.id = si.store_id
                join members m on m.id = :member_id
                where si.code_hash = :code_hash
                limit 1
                """
            ),
            {"code_hash": code_hash, "member_id": member_id},
        ).mappings().first()
        if row is None:
            raise AppException(AuthErrorCode.AUTH_INVITE_INVALID)
        if row["revoked_at"] is not None:
            raise AppException(AuthErrorCode.AUTH_INVITE_REVOKED)
        if row["used_at"] is not None:
            raise AppException(AuthErrorCode.AUTH_INVITE_ALREADY_USED)
        if row["expires_at"] < datetime.now(tz=row["expires_at"].tzinfo):
            raise AppException(AuthErrorCode.AUTH_INVITE_EXPIRED)
        if row["store_status"] != "ACTIVE":
            raise AppException(AuthErrorCode.AUTH_STORE_NOT_ACTIVE)
        if row["member_status"] != "active" or row["member_withdrawn_at"] is not None:
            raise AppException(AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED)
        active_membership = conn.execute(
            text(
                """
                select true as active_membership_exists
                from memberships existing
                where existing.member_id = :member_id
                  and existing.status = 'active'
                limit 1
                """
            ),
            {"member_id": member_id},
        ).mappings().first()
        if active_membership is not None:
            raise AppException(AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE)
        raise AppException(AuthErrorCode.AUTH_INVITE_INVALID)

    @staticmethod
    def _member(row) -> AuthMember:
        return AuthMember(
            id=row["id"],
            email=row["email"],
            name=row["name"],
            oauth_provider=row["oauth_provider"],
            status=row["status"],
            withdrawn_at=row["withdrawn_at"],
        )

    @staticmethod
    def _context(row) -> AuthMembershipContext:
        return AuthMembershipContext(
            member=AuthMember(
                id=row["member_id"],
                email=row["member_email"],
                name=row["member_name"],
                oauth_provider=row["member_oauth_provider"],
                status=row["member_status"],
                withdrawn_at=row["member_withdrawn_at"],
            ),
            store=AuthStore(
                id=row["store_id"],
                name=row["store_name"],
                address=row["store_address"],
                status=row["store_status"],
            ),
            membership=AuthMembership(
                id=row["membership_id"],
                member_id=row["membership_member_id"],
                store_id=row["membership_store_id"],
                store_role=row["membership_store_role"],
                status=row["membership_status"],
            ),
        )

    @staticmethod
    def _refresh_token(row) -> AuthRefreshToken:
        return AuthRefreshToken(
            id=row["id"],
            member_id=row["member_id"],
            expires_at=row["expires_at"],
            revoked_at=row["revoked_at"],
        )
