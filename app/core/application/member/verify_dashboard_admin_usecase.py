#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/member]
# 왜 이 레이어인가: 대시보드 관리자 인증이라는 하나의 유스케이스를 조율한다. 토큰 검증(DashboardTokenVerifier)과
#   관리자 조회/바인딩(DashboardAdminRepository) 포트를 순서대로 엮어 "이 요청자가 유효한 admin인가"를 판정하되,
#   토큰 파싱·DB 접근 같은 실제 I/O는 직접 하지 않고 전부 포트 뒤에 숨긴다. 규칙 조각(email_verified 체크,
#   dev 우회 게이트)은 얇은 조정 로직 수준이라 도메인 서비스가 아니라 조율자에 남는다.
# 의존 규칙: application → ports·domain 만. adapters/fastapi/sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 app.common.error(크로스커팅)와 app.core.ports.dashboard_auth(순수 계약)뿐 —
#   구체 어댑터·인프라 참조 없음. token_verifier/admin_repository 모두 Protocol/ABC 타입으로만 다뤄
#   의존성 역전이 유지된다(구현체는 바깥에서 주입).
#═══════════════════════════════════════════════════════
"""대시보드 관리자 인증 유스케이스.

목적: 들어온 Authorization 헤더를 받아 유효한 platform admin 세션(DashboardAdminSession)으로 환원한다.
핵심 책임:
  - Bearer 토큰을 추출·검증하고, 이메일 검증 여부를 확인한다.
  - oauth subject로 기존 admin을 찾거나, 이메일로 pending admin을 바인딩(최초 로그인 승격)한다.
  - 개발 편의용 dev_mode 우회를 안전 게이트(allow_dev_mode) 뒤에서만 허용한다.
주요 협력자:
  - DashboardTokenVerifier(포트): 액세스 토큰 → claims 검증.
  - DashboardAdminRepository(포트): admin 조회/바인딩.
  - AppException/DashboardErrorCode(공통): 401/403 신호 전달.
"""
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
        # WHY 이중 플래그: dev_mode(요청)만으론 부족하고 allow_dev_mode(환경이 local/dev/test라는 증거)가
        # 함께여야 한다. 운영 환경에서 실수로 인증 우회가 켜지는 걸 생성 시점에 fail-fast로 차단.
        if dev_mode and not allow_dev_mode:
            raise RuntimeError(
                "TEMPIO_ENABLE_DEV_DASHBOARD_AUTH requires TEMPIO_ENVIRONMENT=local/dev/test."
            )
        self.dev_mode = dev_mode

    def execute(self, authorization: str | None) -> DashboardAdminSession:
        # dev 우회: 토큰 검증을 통째로 건너뛰고 아무 활성 admin이나 세션으로 반환.
        # seed된 admin조차 없으면 우회여도 통과시키지 않는다(403).
        if self.dev_mode:
            admin = self.admin_repository.find_any_active_dashboard_admin()
            if admin is None:
                raise AppException(DashboardErrorCode.DASHBOARD_FORBIDDEN)
            return admin

        access_token = self._extract_bearer_token(authorization)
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

    @staticmethod
    def _extract_bearer_token(authorization: str | None) -> str:
        # 헤더 부재는 아직 인증을 시도조차 안 한 상태 → 401(UNAUTHORIZED).
        if not authorization:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)

        # "Bearer <token>" 형식만 허용. scheme 대소문자 무시, 빈 토큰도 거부.
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)

        return token.strip()
