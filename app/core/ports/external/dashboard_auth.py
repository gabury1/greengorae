"""대시보드 관리자 인증의 경계 계약(포트) 정의.

핵심 책임:
- DashboardTokenClaims: 외부 인증기(Supabase)가 주는 토큰 클레임 — 경계에서만 쓰는 계약.
- AdminTokenVerifier: access token → 검증된 클레임으로 바꾸는 검증 포트 계약.
- AdminAuthRepository: OAuth subject/email로 활성 관리자를 조회·바인딩하는 저장소 계약.

인증을 통과한 뒤의 요청자(`DashboardSession`)는 여기 있지 않다 — 그건 외부와 주고받는
계약이 아니라 도메인이 소유하는 값객체라 `domain/models/auth/values/session.py`에 있고,
모바일 쪽 짝(`MobileSession`)과 나란히 산다. 채널마다 인증 체계가 달라 세션이 두 벌인데,
한쪽만 포트에 얹혀 있어 짝이 안 보이던 것을 맞춘 것이다.

주요 협력자: 이 포트들을 '조율'하는 application 유스케이스(로그인 처리 등)와,
이 Protocol을 실제 OAuth 검증기·DB 저장소로 '구현'하는 outbound 어댑터.
이 파일 자신은 어느 쪽 구현도 알지 못한다(의존성 역전).
"""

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

    # email로 초대된 pending 관리자를 처음 로그인 시 subject에 묶는다 — 최초 가입 경로.
    def bind_pending_dashboard_admin_by_email(
        self,
        oauth_provider: str,
        email: str,
        oauth_subject: str,
    ) -> DashboardSession | None:
        """Returns:
        `pending:<email>` 자리표시 subject로 대기 중인 platform admin·active·미탈퇴
        행을 못 찾으면(이미 바인딩됐거나 애초에 없으면) None.
        """
        ...

    def find_any_active_dashboard_admin(self) -> DashboardSession | None:
        """dev 모드용 — 아무 활성 platform admin 1명 (seed된 admin).

        Returns:
            platform admin·active·미탈퇴 조건을 만족하는 행이 하나도 없으면 None.
        """
        # 실제 OAuth 없이 개발할 때 인증을 우회하기 위한 계약 (구현이 dev에서만 쓰도록).
        ...
