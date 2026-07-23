import pytest

from app.common.error import AppException, DashboardErrorCode
from app.core.application.member import VerifyDashboardAdminUsecase
from app.core.ports.external.dashboard_auth import DashboardAdminSession, DashboardTokenClaims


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

    # 계약: 어댑터가 스킴을 벗겨 낸 access_token(순수 토큰)을 넘긴다.
    result = usecase.execute("dashboard-token")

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

    result = usecase.execute("dashboard-token")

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
        usecase.execute("dashboard-token")

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_FORBIDDEN


def test_verify_dashboard_admin_rejects_unverified_email():
    # email_verified=False면 신원을 신뢰할 수 없어 승격 후보에서 배제(403).
    # 검증 안 된 이메일이 pending 관리자 계정을 낚아채지 못하도록, bind(승격) 경로에
    # 도달하기 전에 차단돼야 한다.
    claims = DashboardTokenClaims(
        oauth_subject="supabase-sub-4",
        email="admin@example.com",
        email_verified=False,
    )
    pending = DashboardAdminSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a69",
        email="admin@example.com",
    )
    repo = FakeDashboardAdminRepository(pending_admin=pending)
    usecase = VerifyDashboardAdminUsecase(FakeDashboardTokenVerifier(claims), repo)

    with pytest.raises(AppException) as exc_info:
        usecase.execute("dashboard-token")

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_FORBIDDEN
    # 조회/승격 경로에 아예 진입하지 않았음을 확인 — 미검증 이메일이 차단선을 넘지 못한다.
    assert repo.subject_calls == []
    assert repo.pending_calls == []


def test_verify_dashboard_admin_requires_bearer_token():
    usecase = VerifyDashboardAdminUsecase(
        FakeDashboardTokenVerifier(None),
        FakeDashboardAdminRepository(),
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(None)

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_UNAUTHORIZED


# ── dev 모드 (TEMPIO_ENABLE_DEV_DASHBOARD_AUTH) ─────────────────────────────
# 인증 체계가 정식 OAuth로 갈아타기 전까지, 로컬/E2E 검증에서 Bearer 없이
# seed된 platform admin으로 통과시키는 개발용 우회. 기본값 off.


class FakeDevAdminRepository(FakeDashboardAdminRepository):
    def __init__(self, any_admin: DashboardAdminSession | None = None, **kwargs):
        super().__init__(**kwargs)
        self.any_admin = any_admin
        self.any_calls = 0

    def find_any_active_dashboard_admin(self) -> DashboardAdminSession | None:
        self.any_calls += 1
        return self.any_admin


def test_dev_mode_bypasses_bearer_and_returns_seeded_admin():
    admin = DashboardAdminSession(member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67", email="dev@local")
    verifier = FakeDashboardTokenVerifier(None)
    repo = FakeDevAdminRepository(any_admin=admin)
    usecase = VerifyDashboardAdminUsecase(
        verifier,
        repo,
        dev_mode=True,
        allow_dev_mode=True,
    )

    result = usecase.execute(None)  # Authorization 헤더 없음

    assert result == admin
    assert verifier.calls == []  # 토큰 검증 안 거침


def test_dev_mode_without_seeded_admin_raises_forbidden():
    usecase = VerifyDashboardAdminUsecase(
        FakeDashboardTokenVerifier(None),
        FakeDevAdminRepository(any_admin=None),
        dev_mode=True,
        allow_dev_mode=True,
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(None)

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_FORBIDDEN


def test_dev_mode_requires_explicit_local_dev_or_test_allowance():
    with pytest.raises(RuntimeError, match="TEMPIO_ENABLE_DEV_DASHBOARD_AUTH"):
        VerifyDashboardAdminUsecase(
            FakeDashboardTokenVerifier(None),
            FakeDevAdminRepository(any_admin=None),
            dev_mode=True,
        )


def test_dev_mode_off_by_default_keeps_bearer_required():
    usecase = VerifyDashboardAdminUsecase(
        FakeDashboardTokenVerifier(None), FakeDevAdminRepository(any_admin=None)
    )

    with pytest.raises(AppException) as exc_info:
        usecase.execute(None)

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_UNAUTHORIZED
