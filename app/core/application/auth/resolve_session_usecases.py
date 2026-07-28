"""토큰을 세션으로 환원하는 유스케이스 — 채널마다 한 벌씩.

같은 일의 두 채널판이라 나란히 둔다. 인증 체계가 갈려 있어(모바일은 우리가 토큰을
발급·회전하고, 대시보드는 외부 토큰을 검증만 한다) 구현은 다르지만, 하는 일은 하나다 —
**액세스 토큰을 받아 그 요청자가 누구인지(세션)로 바꾼다.**

짝이 한 파일에 있어야 대칭이 보인다. 세션 값객체(`MobileSession`·`DashboardSession`)도
같은 이유로 `domain/models/auth/values/session.py` 한 파일에 나란히 산다.

    ResolveMobileSessionUsecase      우리 토큰 → 매장 스코프 세션(member·store·role)
    ResolveDashboardSessionUsecase   외부 토큰 → 플랫폼 관리자 세션(member·email·권한)

이름의 축을 맞췄다. 전에는 `GetCurrentSession`(Get + 시점 표현)과
`VerifyDashboardAdmin`(Verify + 역할 표현)이라 같은 일인 줄 몰랐다.
"""

from app.common.error import AppException, DashboardErrorCode
from app.core.application.auth.helpers.session_builder import build_current_session
from app.core.domain.services.auth_service import (
    ensure_access_claim_matches_context,
    ensure_session_context_allowed,
)
from app.core.ports.external.auth_token import TokenVerifier
from app.core.ports.external.dashboard_auth import (
    AdminAuthRepository,
    AdminTokenVerifier,
    DashboardSession,
)
from app.core.ports.repositories.auth_repository import AuthRepository


class ResolveMobileSessionUsecase:
    def __init__(
        self,
        auth_repository: AuthRepository,
        token_verifier: TokenVerifier,
    ):
        """세션 조회에 필요한 저장소·토큰 검증기 포트를 주입받아 보관한다."""
        # 포트는 선택적으로 주입(테스트/부분배선 편의). 실제 사용 전 execute에서 존재를 강제한다.
        self.auth_repository = auth_repository
        self.token_verifier = token_verifier

    def execute(self, access_token: str, *, allow_inactive_store: bool = False):
        """액세스 토큰을 검증해 현재 로그인 세션(MobileSession)을 복원한다."""
        claims = self.token_verifier.verify_access_token(access_token)
        context = ensure_session_context_allowed(
            self.auth_repository.find_active_membership_context_by_member_id_and_store_id(
                claims.member_id,
                claims.store_id,
            ),
            # allow_inactive_store=True면 비활성 매장도 통과(관리/특수 흐름). 기본은 활성 매장만 허용.
            require_active_store=not allow_inactive_store,
        )
        # 토큰이 지목한 주체와 조회된 컨텍스트가 어긋나면(토큰 재사용·불일치) 차단.
        ensure_access_claim_matches_context(claims, context)
        return build_current_session(context)


"""
    HACK : 현재는 유저 로그인을 진행하지 않고 대시보드에 진입한 모든 유저를 '관리자' 취급하고 있음.
    현재는 충분하나 추후 수정 요함.
    FIXME : google 등 하드코딩 제거

    🔴 TODO(대시보드 API 무인증 노출) — 정식 오픈 전에 반드시 닫는다.
      아래 `dev_mode` 분기는 **토큰 검증을 통째로 건너뛴다.** 그런데 운영 컨테이너
      (EC2 15.164.32.197)에 `TEMPIO_ENABLE_DEV_DASHBOARD_AUTH=true` 와
      `TEMPIO_ENVIRONMENT=local` 이 함께 들어가 있어, 아래 fail-fast 가드
      (`dev_mode and not allow_dev_mode`)가 열려 버린다.
      실측(2026-07-28): `GET https://api.greengorae.com/api/v1/dashboard/users` 를
      Authorization 헤더 없이 호출해 HTTP 200 + 회원 7명 전체를 받았다.
      노출 범위는 대시보드 라우트 39개 전부 — GET 17 / POST 10 / PATCH 4 / PUT 2 /
      DELETE 6 이고, 그중 `POST /dashboard/stores/{id}/commands` 는 실매장 에어컨에
      IR 명령을 쏜다.
      ⚠️ 단순히 끄면 대시보드가 멈춘다 — 운영에 `SUPABASE_*` 환경변수가 0개라
      `not_configured_dashboard_token_verifier` 가 물려 있고, 이 우회가 대시보드를
      돌아가게 하는 유일한 장치다. `~/.claude/skills/ac-control` 도 "무인증(2026-07 현재)"
      을 전제로 쓰고 있다.
      가장 작은 조치(코드 3줄, 검토 완료): `dashboard_router` 에 라우터 레벨로
      `dependencies=[Depends(get_required_api_key_verifier)]` 를 걸고(검증기·`TEMPIO_API_KEY`
      는 운영에 이미 있고 device 라우트가 같은 방식을 쓴다), FE `client.ts` 와 ac-control
      스킬에 `X-API-Key` 헤더를 추가한다. 정적 공유키라 "누가 눌렀나"는 여전히 모른다 —
      그건 Supabase 연결 때 함께 푼다.
      은수 판단(2026-07-28): 아직 정식 오픈 전이라 지금은 구조 개편에 집중하고 뒤로 미룸.
"""
class ResolveDashboardSessionUsecase:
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

    def execute(self, access_token: str | None) -> DashboardSession:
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

        # 등록된 admin 을 oauth subject(안정적 고유 id)로 조회. 화이트리스트 방식이라,
        # 유효한 토큰이라도 등록돼 있지 않으면 인가 거부(403)다 — 인증됨 ≠ 인가됨.
        #
        # 전에는 여기 2차로 "pending admin 을 이메일로 찾아 이번 subject 에 바인딩(최초 로그인
        # 승격)"이 있었다. 그 승격이 찾던 `pending:<email>` 행을 만드는 경로가 사라졌고
        # (`POST /dashboard/users` 폐쇄, 2026-07-28), 위 dev 우회 때문에 프로덕션에서 이 줄까지
        # 도달한 적도 없어 함께 걷었다. 관리자 등록 방식은 Supabase 를 붙일 때 새로 정한다 —
        # 회원 행을 미리 만들어 가짜 신원을 심는 대신 이메일 allowlist 쪽이 위조가 없다.
        admin = self.admin_repository.find_active_dashboard_admin_by_subject(
            "google",
            claims.oauth_subject,
        )
        if admin is not None:
            return admin

        raise AppException(DashboardErrorCode.DASHBOARD_FORBIDDEN)
