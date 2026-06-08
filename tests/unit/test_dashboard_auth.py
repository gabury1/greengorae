import pytest

from app.common.error import AppException, DashboardErrorCode
from app.core.application.dashboard import VerifyDashboardAdminUsecase
from app.core.ports.dashboard_auth import DashboardAdminSession, DashboardTokenClaims


class FakeDashboardTokenVerifier:
    def __init__(self, claims: DashboardTokenClaims | None):
        self.claims = claims
        self.calls = []

    def verify(self, access_token: str) -> DashboardTokenClaims:
        self.calls.append(access_token)
        if self.claims is None:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)
        return self.claims


class FakeDashboardAdminRepository:
    def __init__(
        self,
        existing_admin: DashboardAdminSession | None = None,
        pending_admin: DashboardAdminSession | None = None,
    ):
        self.existing_admin = existing_admin
        self.pending_admin = pending_admin
        self.subject_calls = []
        self.pending_calls = []

    def find_active_dashboard_admin_by_subject(
        self,
        oauth_provider: str,
        oauth_subject: str,
    ) -> DashboardAdminSession | None:
        self.subject_calls.append((oauth_provider, oauth_subject))
        return self.existing_admin

    def bind_pending_dashboard_admin_by_email(
        self,
        oauth_provider: str,
        email: str,
        oauth_subject: str,
    ) -> DashboardAdminSession | None:
        self.pending_calls.append((oauth_provider, email, oauth_subject))
        return self.pending_admin


def test_verify_dashboard_admin_returns_existing_platform_admin():
    claims = DashboardTokenClaims(
        oauth_subject="supabase-sub-1",
        email="admin@example.com",
        email_verified=True,
    )
    admin = DashboardAdminSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        email="admin@example.com",
    )
    verifier = FakeDashboardTokenVerifier(claims)
    repo = FakeDashboardAdminRepository(existing_admin=admin)
    usecase = VerifyDashboardAdminUsecase(verifier, repo)

    result = usecase.execute("Bearer dashboard-token")

    assert result == admin
    assert verifier.calls == ["dashboard-token"]
    assert repo.subject_calls == [("google", "supabase-sub-1")]
    assert repo.pending_calls == []


def test_verify_dashboard_admin_binds_pending_email_row_on_first_login():
    claims = DashboardTokenClaims(
        oauth_subject="supabase-sub-2",
        email="admin@example.com",
        email_verified=True,
    )
    admin = DashboardAdminSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        email="admin@example.com",
    )
    verifier = FakeDashboardTokenVerifier(claims)
    repo = FakeDashboardAdminRepository(pending_admin=admin)
    usecase = VerifyDashboardAdminUsecase(verifier, repo)

    result = usecase.execute("Bearer dashboard-token")

    assert result == admin
    assert repo.subject_calls == [("google", "supabase-sub-2")]
    assert repo.pending_calls == [("google", "admin@example.com", "supabase-sub-2")]


def test_verify_dashboard_admin_rejects_when_no_platform_admin_row_exists():
    claims = DashboardTokenClaims(
        oauth_subject="supabase-sub-3",
        email="not-admin@example.com",
        email_verified=True,
    )
    usecase = VerifyDashboardAdminUsecase(
        FakeDashboardTokenVerifier(claims),
        FakeDashboardAdminRepository(),
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute("Bearer dashboard-token")

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_FORBIDDEN


def test_verify_dashboard_admin_requires_bearer_token():
    usecase = VerifyDashboardAdminUsecase(
        FakeDashboardTokenVerifier(None),
        FakeDashboardAdminRepository(),
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(None)

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_UNAUTHORIZED
