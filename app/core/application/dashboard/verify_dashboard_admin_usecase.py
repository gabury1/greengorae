from app.common.error import AppException, DashboardErrorCode
from app.core.ports.dashboard_auth import (
    DashboardAdminRepository,
    DashboardAdminSession,
    DashboardTokenVerifier,
)


class VerifyDashboardAdminUsecase:
    def __init__(
        self,
        token_verifier: DashboardTokenVerifier,
        admin_repository: DashboardAdminRepository,
        dev_mode: bool = False,
        allow_dev_mode: bool = False,
    ):
        self.token_verifier = token_verifier
        self.admin_repository = admin_repository
        # 정식 OAuth 전환 전까지의 개발용 우회 (TEMPIO_ENABLE_DEV_DASHBOARD_AUTH).
        # 켜면 Bearer 없이 seed된 platform admin으로 통과한다. 기본 off.
        if dev_mode and not allow_dev_mode:
            raise RuntimeError(
                "TEMPIO_ENABLE_DEV_DASHBOARD_AUTH requires TEMPIO_ENVIRONMENT=local/dev/test."
            )
        self.dev_mode = dev_mode

    def execute(self, authorization: str | None) -> DashboardAdminSession:
        if self.dev_mode:
            admin = self.admin_repository.find_any_active_dashboard_admin()
            if admin is None:
                raise AppException(DashboardErrorCode.DASHBOARD_FORBIDDEN)
            return admin

        access_token = self._extract_bearer_token(authorization)
        claims = self.token_verifier.verify(access_token)

        if not claims.email or not claims.email_verified:
            raise AppException(DashboardErrorCode.DASHBOARD_FORBIDDEN)

        admin = self.admin_repository.find_active_dashboard_admin_by_subject(
            "google",
            claims.oauth_subject,
        )
        if admin is not None:
            return admin

        admin = self.admin_repository.bind_pending_dashboard_admin_by_email(
            "google",
            claims.email,
            claims.oauth_subject,
        )
        if admin is not None:
            return admin

        raise AppException(DashboardErrorCode.DASHBOARD_FORBIDDEN)

    @staticmethod
    def _extract_bearer_token(authorization: str | None) -> str:
        if not authorization:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)

        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)

        return token.strip()
