"""대시보드 관리자 인증의 경계 계약(포트) 정의."""

from dataclasses import dataclass
from typing import Protocol

from app.core.domain.models.auth.values.session import DashboardSession as DashboardSession


@dataclass(frozen=True)
class DashboardTokenClaims:
    oauth_subject: str
    email: str
    email_verified: bool


class AdminTokenVerifier(Protocol):
    def verify(self, access_token: str) -> DashboardTokenClaims:
        """Raises:
        AppException: 검증 수단(Supabase 프로젝트 설정 등)이 갖춰지지 않았으면
            — 아직 정식 검증기가 배선되지 않은 자리표시 구현도 이 경우로
            수렴한다 — DashboardErrorCode.DASHBOARD_AUTH_NOT_CONFIGURED. 토큰
            디코딩·발급자(iss)·audience(aud)·만료(exp) 검증 중 하나라도
            실패하면 DashboardErrorCode.DASHBOARD_UNAUTHORIZED. 그 모두를
            통과해도 신원 3요소(subject·email·email 인증 여부) 중 하나라도
            확인되지 않으면 DashboardErrorCode.DASHBOARD_FORBIDDEN.
        """
        ...


class AdminAuthRepository(Protocol):
    # 이미 subject가 바인딩된 활성 관리자 조회 — 재방문 로그인의 정상 경로.
    def find_active_dashboard_admin_by_subject(
        self,
        oauth_provider: str,
        oauth_subject: str,
    ) -> DashboardSession | None:
        """Returns:
        (oauth_provider, oauth_subject)로 platform admin·active·미탈퇴 조건을 모두
        만족하는 관리자를 못 찾으면 None(예외를 던지지 않는다).
        """
        ...

    def find_any_active_dashboard_admin(self) -> DashboardSession | None:
        """dev 모드용 — 아무 활성 platform admin 1명 (seed된 admin).

        Returns:
            platform admin·active·미탈퇴 조건을 만족하는 행이 하나도 없으면 None.
        """
        # 실제 OAuth 없이 개발할 때 인증을 우회하기 위한 계약 (구현이 dev에서만 쓰도록).
        ...
