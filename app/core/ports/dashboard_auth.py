from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class DashboardTokenClaims:
    oauth_subject: str
    email: str
    email_verified: bool


@dataclass(frozen=True)
class DashboardAdminSession:
    member_id: str
    email: str


class DashboardTokenVerifier(Protocol):
    def verify(self, access_token: str) -> DashboardTokenClaims: ...


class DashboardAdminRepository(Protocol):
    def find_active_dashboard_admin_by_subject(
        self,
        oauth_provider: str,
        oauth_subject: str,
    ) -> DashboardAdminSession | None: ...

    def bind_pending_dashboard_admin_by_email(
        self,
        oauth_provider: str,
        email: str,
        oauth_subject: str,
    ) -> DashboardAdminSession | None: ...

    def find_any_active_dashboard_admin(self) -> DashboardAdminSession | None:
        """dev 모드용 — 아무 활성 platform admin 1명 (seed된 admin)."""
        ...
