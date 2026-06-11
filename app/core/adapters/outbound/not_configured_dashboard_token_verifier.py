from app.common.error import AppException, DashboardErrorCode
from app.core.ports.dashboard_auth import DashboardTokenClaims, DashboardTokenVerifier


# 포트를 명시 상속한다 — Protocol이라 의무는 아니지만, 구현체임을 코드에 드러내고
# 타입체커가 시그니처 불일치를 잡게 하는 팀 스타일 (회의 안건 2026-06-11).
class NotConfiguredDashboardTokenVerifier(DashboardTokenVerifier):
    """정식 OAuth 검증기(자체 구현 예정)가 오기 전까지의 자리표시 어댑터.

    토큰이 와도 검증할 수단이 없으므로 DASHBOARD_AUTH_NOT_CONFIGURED를 던진다.
    dev 모드(TEMPIO_ENABLE_DEV_DASHBOARD_AUTH)는 판정자 단계에서 이 검증기를
    거치지 않으므로 영향 없다.
    """

    def verify(self, access_token: str) -> DashboardTokenClaims:
        raise AppException(DashboardErrorCode.DASHBOARD_AUTH_NOT_CONFIGURED)
