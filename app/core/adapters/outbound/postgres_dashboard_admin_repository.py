from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.core.ports.dashboard_auth import DashboardAdminSession


class PostgresDashboardAdminRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def find_active_dashboard_admin_by_subject(
        self,
        oauth_provider: str,
        oauth_subject: str,
    ) -> DashboardAdminSession | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    select id::text as member_id, email
                    from members
                    where oauth_provider = :oauth_provider
                      and oauth_subject = :oauth_subject
                      and is_platform_admin = true
                      and status = 'active'
                      and withdrawn_at is null
                    limit 1
                    """
                ),
                {
                    "oauth_provider": oauth_provider,
                    "oauth_subject": oauth_subject,
                },
            ).mappings().first()

        return self._session_or_none(row)

    def bind_pending_dashboard_admin_by_email(
        self,
        oauth_provider: str,
        email: str,
        oauth_subject: str,
    ) -> DashboardAdminSession | None:
        pending_subject = f"pending:{email}"
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    """
                    update members
                    set oauth_subject = :oauth_subject,
                        updated_at = now()
                    where id = (
                        select id
                        from members
                        where oauth_provider = :oauth_provider
                          and oauth_subject = :pending_subject
                          and email = :email
                          and is_platform_admin = true
                          and status = 'active'
                          and withdrawn_at is null
                        order by created_at asc
                        limit 1
                    )
                    returning id::text as member_id, email
                    """
                ),
                {
                    "oauth_provider": oauth_provider,
                    "pending_subject": pending_subject,
                    "email": email,
                    "oauth_subject": oauth_subject,
                },
            ).mappings().first()

        return self._session_or_none(row)

    @staticmethod
    def _session_or_none(row) -> DashboardAdminSession | None:
        if row is None:
            return None
        return DashboardAdminSession(
            member_id=row["member_id"],
            email=row["email"],
        )

    def find_any_active_dashboard_admin(self) -> DashboardAdminSession | None:
        """dev 모드용 — seed된 활성 platform admin 1명."""
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    select id::text as member_id, email
                    from members
                    where is_platform_admin = true
                      and status = 'active'
                      and withdrawn_at is null
                    order by created_at asc
                    limit 1
                    """
                )
            ).mappings().first()
        return self._session_or_none(row)
