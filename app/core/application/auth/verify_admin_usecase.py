"""대시보드 관리자 인증 유스케이스.

목적: 어댑터가 추출한 액세스 토큰을 받아 유효한 platform admin 세션(DashboardAdminSession)으로 환원한다.
핵심 책임:
  - 액세스 토큰을 검증하고, 이메일 검증 여부를 확인한다.
  - oauth subject로 기존 admin을 찾거나, 이메일로 pending admin을 바인딩(최초 로그인 승격)한다.
  - 개발 편의용 dev_mode 우회를 안전 게이트(allow_dev_mode) 뒤에서만 허용한다.
주요 협력자:
  - AdminTokenVerifier(포트): 액세스 토큰 → claims 검증.
  - AdminAuthRepository(포트): admin 조회/바인딩.
  - AppException/DashboardErrorCode(공통): 401/403 신호 전달.
"""

from app.common.error import AppException, DashboardErrorCode
from app.core.ports.external.dashboard_auth import (
    AdminAuthRepository,
    DashboardAdminSession,
    AdminTokenVerifier,
)

"""
    HACK : 현재는 유저 로그인을 진행하지 않고 대시보드에 진입한 모든 유저를 '관리자' 취급하고 있음. 
    현재는 충분하나 추후 수정 요함.
    FIXME : google 등 하드코딩 제거
"""
class VerifyDashboardAdminUsecase:
    def __init__(
        self,
        token_verifier: AdminTokenVerifier,
        admin_repository: AdminAuthRepository,
        dev_mode: bool = False,
        allow_dev_mode: bool = False,
    ):
        self.token_verifier = token_verifier
        self.admin_repository = admin_repository
        # 정식 OAuth 전환 전까지의 개발용 우회 (TEMPIO_ENABLE_DEV_DASHBOARD_AUTH).
        # 켜면 Bearer 없이 seed된 platform admin으로 통과한다. 기본 off.
        # WHY 이중 플래그: dev_mode(요청)만으론 부족하고 allow_dev_mode(환경이 local/dev/test라는 증거)가
        # 함께여야 한다. 운영 환경에서 실수로 인증 우회가 켜지는 걸 생성 시점에 fail-fast로 차단.
        if dev_mode and not allow_dev_mode:
            raise RuntimeError("TEMPIO_ENABLE_DEV_DASHBOARD_AUTH requires TEMPIO_ENVIRONMENT=local/dev/test.")
        self.dev_mode = dev_mode

    def execute(self, access_token: str | None) -> DashboardAdminSession:
        # dev 우회: 토큰 검증을 통째로 건너뛰고 아무 활성 admin이나 세션으로 반환.
        # seed된 admin조차 없으면 우회여도 통과시키지 않는다(403).
        # 이 분기가 401 판정보다 앞에 있어야 한다 — 어댑터가 헤더 부재 시 access_token=None을
        # 그대로 넘기므로, 401을 여기보다 앞(어댑터/의존성)으로 올리면 헤더 없는 dev 요청이
        # 유스케이스에 닿기 전에 401이 되어 dev_mode 진입 경로가 죽는다.
        if self.dev_mode:
            admin = self.admin_repository.find_any_active_dashboard_admin()
            if admin is None:
                raise AppException(DashboardErrorCode.DASHBOARD_FORBIDDEN)
            return admin

        # 헤더 부재·비-Bearer 스킴·빈 토큰은 어댑터의 HTTPBearer(auto_error=False)가 이미
        # None으로 걸러 넘긴다 → 아직 인증을 시도조차 안 한 상태 → 401(UNAUTHORIZED).
        if not access_token:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)

        claims = self.token_verifier.verify(access_token)

        # 검증된 이메일이 아니면 신원을 신뢰할 수 없으므로 승격 후보에서 배제(인증됨≠인가됨 → 403).
        if not claims.email or not claims.email_verified:
            raise AppException(DashboardErrorCode.DASHBOARD_FORBIDDEN)

        # 1차: 이미 바인딩된 admin을 oauth subject(안정적 고유 id)로 조회. 있으면 즉시 통과.
        admin = self.admin_repository.find_active_dashboard_admin_by_subject(
            "google",
            claims.oauth_subject,
        )
        if admin is not None:
            return admin

        # 2차: subject 매칭 실패 시, 사전 등록된 pending admin을 이메일로 찾아 이번 subject에 바인딩(최초 로그인 승격).
        admin = self.admin_repository.bind_pending_dashboard_admin_by_email(
            "google",
            claims.email,
            claims.oauth_subject,
        )
        if admin is not None:
            return admin

        # 유효 토큰이라도 등록/승격 대상이 아니면 인가 거부(403). 화이트리스트 방식.
        raise AppException(DashboardErrorCode.DASHBOARD_FORBIDDEN)
