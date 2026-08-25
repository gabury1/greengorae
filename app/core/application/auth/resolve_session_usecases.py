"""application · Usecase — 액세스 토큰을 "이 요청자가 누구인지"로 바꾼다. 채널마다 한 벌씩.

같은 일의 두 채널판이라 나란히 둔다. 인증 체계가 갈려 있어(모바일은 우리가 토큰을
발급·회전하고, 대시보드는 외부 토큰을 검증만 한다) 구현은 다르지만 하는 일은 하나다.
짝이 한 파일에 있어야 대칭이 보인다 — 세션 값객체도 같은 이유로 한 파일에 나란히 산다.

    ResolveMobileSessionUsecase      우리 토큰 → 매장 스코프 세션(member·store·role)
    ResolveDashboardSessionUsecase   외부 토큰 → 플랫폼 관리자 세션(member·email·권한)

- 검증 → 컨텍스트 조회 → 게이트 → 세션 조립. 대시보드판은 조회 대신 화이트리스트 대조다.
- 판정은 짓지 않는다. 모바일판은 `SessionGateService` 의 게이트 둘에 맡긴다.
- 트랜잭션을 열지 않는다. 둘 다 읽기뿐이다.
"""

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.services.auth.session_gate_service import SessionGateService
from app.core.ports.contracts.session import SessionContextView
from app.core.ports.external.auth_token import TokenVerifier
from app.core.ports.external.dashboard_auth import (
    AdminAuthRepository,
    AdminTokenVerifier,
    DashboardSession,
)
from app.core.ports.queries.session_queries import SessionQueries


def _auth_me_data(context: SessionContextView) -> dict:
    """로그인 직후 화면이 한 번에 읽을 회원·매장·소속 3블록.

    `None` 을 빈 문자열로 정규화한다 — 이름·이메일·주소는 비어 있을 수 있고, 그대로
    내보내면 받는 쪽이 블록마다 null 방어를 쓴다.
    """
    return {
        "member": {
            "id": str(context.member.id),
            "email": context.member.email or "",
            "display_name": context.member.name or "",
            "provider": context.member.oauth_provider,
        },
        "store": {
            "id": str(context.store.id),
            "name": context.store.name,
            "address": context.store.address,
        },
        "membership": {
            "role": context.membership.store_role,
            "status": context.membership.status,
        },
    }


def _build_current_session(context: SessionContextView) -> MobileSession:
    """신원 셋과 화면용 페이로드를 한 값으로 묶는다.

    묶어 두는 이유는 이 뒤로 라우터가 컨텍스트를 다시 풀 일이 없게 하기 위해서다 —
    `MobileSession` 하나만 들고 다니면 된다.
    """
    return MobileSession(
        member_id=str(context.member.id),
        store_id=str(context.store.id),
        store_role=context.membership.store_role,
        auth_me_data=_auth_me_data(context),
    )


class ResolveMobileSessionUsecase:
    """우리가 발급한 액세스 토큰을 매장 스코프 세션으로 되돌린다."""

    def __init__(
        self,
        session_queries: SessionQueries,
        token_verifier: TokenVerifier,
        session_gate_service: SessionGateService,
    ):
        self.session_queries = session_queries
        self.token_verifier = token_verifier
        self.session_gate_service = session_gate_service

    def execute(self, *, access_token: str, allow_inactive_store: bool = False) -> MobileSession:
        """액세스 토큰이 가리키는 회원·매장·역할을 지금 상태로 다시 확인해 세션을 세운다.

        1. 토큰을 검증해 클레임(회원·매장)으로 환원한다.
        2. 그 조합의 소속을 조회하고 게이트를 태운다.
        3. 클레임이 든 매장·역할이 **지금**과 같은지 대조한다.
        4. 통과한 컨텍스트로 세션 값을 조립한다.

        Args:
            access_token: 모바일이 보낸 Bearer 토큰 원문.
            allow_inactive_store: 참이면 매장 상태 검사만 건너뛴다 — 매장이 아직 준비 중일
                때 도는 흐름이 있다. 회원·소속 게이트는 그대로 걸린다.
        Returns:
            신원과 화면용 페이로드를 품은 모바일 세션.
        Raises:
            AppException: 토큰이 위조·만료면 검증기가, 소속이 없거나 열 수 없는 상태면
                게이트가 던진다. 클레임과 지금이 어긋나면 `AUTH_TOKEN_INVALID`.
        """

        # 1 위조·만료 판정은 토큰 어댑터 뒤에 있다. 여기는 환원된 클레임만 받는다.
        claims = self.token_verifier.verify_access_token(access_token)

        # 2 토큰의 매장까지 좁혀 조회한다 — 다점포 회원이라 member_id 만으로는 못 고른다.
        context = self.session_gate_service.ensure_session_context_allowed(
            self.session_queries.find_session_context(
                claims.member_id,
                claims.store_id,
            ),
            require_active_store=not allow_inactive_store,
        )

        # 3 토큰은 과거에 서명됐다. 그 사이 소속이 옮겨지거나 역할이 내려갔을 수 있다.
        self.session_gate_service.ensure_access_claim_matches_context(claims, context)

        # 4 화면이 컨텍스트를 다시 풀지 않도록 한 값으로 묶는다.
        return _build_current_session(context)


class ResolveDashboardSessionUsecase:
    """외부(Supabase) 토큰을 플랫폼 관리자 세션으로 되돌린다. 등록된 관리자만 통과한다.

    TODO 대시보드 API 무인증 노출 — 정식 오픈 전에 반드시 닫는다.
    아래 `dev_mode` 분기는 **토큰 검증을 통째로 건너뛴다.** 그런데 운영 컨테이너
    (EC2 15.164.32.197)에 `TEMPIO_ENABLE_DEV_DASHBOARD_AUTH=true` 와
    `TEMPIO_ENVIRONMENT=local` 이 함께 들어가 있어, 생성자의 fail-fast 가드가 열려 버린다.
    실측(2026-07-28): `GET https://api.greengorae.com/api/v1/dashboard/users` 를
    Authorization 헤더 없이 호출해 HTTP 200 + 회원 7명 전체를 받았다. 노출 범위는 대시보드
    라우트 39개 전부이고, 그중 `POST /dashboard/stores/{id}/commands` 는 실매장 에어컨에
    IR 명령을 쏜다.

    단순히 끄면 대시보드가 멈춘다 — 운영에 `SUPABASE_*` 환경변수가 0개라
    `not_configured_dashboard_token_verifier` 가 물려 있고, 이 우회가 대시보드를 돌아가게
    하는 유일한 장치다. 가장 작은 조치(코드 3줄, 검토 완료): `dashboard_router` 에 라우터
    레벨로 `dependencies=[Depends(get_required_api_key_verifier)]` 를 걸고, FE `client.ts` 와
    ac-control 스킬에 `X-API-Key` 헤더를 추가한다. 정적 공유키라 "누가 눌렀나"는 여전히
    모른다 — 그건 Supabase 연결 때 함께 푼다.

    아직 정식 오픈 전이라 구조 개편에 집중하고 이 문제는 뒤로 미룬다.

    FIXME 제공자 `"google"` 이 아래 조회에 하드코딩돼 있다.
    """

    def __init__(
        self,
        token_verifier: AdminTokenVerifier,
        admin_repository: AdminAuthRepository,
        dev_mode: bool = False,
        allow_dev_mode: bool = False,
    ):
        self.token_verifier = token_verifier
        self.admin_repository = admin_repository
        # 플래그가 둘인 이유: `dev_mode`(요청)만으론 부족하고 `allow_dev_mode`(환경이
        # local/dev/test 라는 증거)가 함께여야 한다. 운영에서 실수로 인증 우회가 켜지는 것을
        # **생성 시점에** 막는다 — 요청 시점이면 이미 배포된 뒤다.
        if dev_mode and not allow_dev_mode:
            raise RuntimeError("TEMPIO_ENABLE_DEV_DASHBOARD_AUTH requires TEMPIO_ENVIRONMENT=local/dev/test.")
        self.dev_mode = dev_mode

    def execute(self, *, access_token: str | None) -> DashboardSession:
        """외부 토큰이 가리키는 사람이 등록된 관리자인지 보고 세션을 돌려준다.

        1. dev 우회가 켜져 있으면 검증을 건너뛰고 아무 활성 관리자나 준다(위 TODO).
        2. 토큰이 없으면 아직 인증을 시도조차 안 한 상태라 401 이다.
        3. 토큰을 검증하고, 이메일이 검증된 신원인지 본다.
        4. oauth subject 로 등록된 관리자를 찾는다. 없으면 인가 거부다.

        Args:
            access_token: Bearer 토큰 원문. 헤더가 없으면 어댑터가 `None` 을 그대로 넘긴다.
        Returns:
            플랫폼 관리자 세션.
        Raises:
            AppException: 토큰이 없으면 `DASHBOARD_UNAUTHORIZED`. 이메일이 미검증이거나
                등록된 관리자가 아니면 `DASHBOARD_FORBIDDEN` — 인증됨과 인가됨은 다르다.
        """

        # 1 이 분기가 401 판정보다 **앞**이어야 한다. 어댑터가 헤더 부재 시 `None` 을 그대로
        #   넘기므로, 401 을 앞으로 올리면 헤더 없는 dev 요청이 여기 닿기 전에 죽는다.
        #   seed 된 관리자조차 없으면 우회여도 통과시키지 않는다.
        if self.dev_mode:
            admin = self.admin_repository.find_any_active_dashboard_admin()
            if admin is None:
                raise AppException(DashboardErrorCode.DASHBOARD_FORBIDDEN)
            return admin

        # 2 헤더 부재·비-Bearer 스킴·빈 토큰은 어댑터의 `HTTPBearer(auto_error=False)` 가 이미
        #   `None` 으로 걸러 넘긴다 — 아직 인증을 시도조차 안 한 상태라 401 이다.
        if not access_token:
            raise AppException(DashboardErrorCode.DASHBOARD_UNAUTHORIZED)

        claims = self.token_verifier.verify(access_token)

        # 3 검증된 이메일이 아니면 신원을 신뢰할 수 없다.
        if not claims.email or not claims.email_verified:
            raise AppException(DashboardErrorCode.DASHBOARD_FORBIDDEN)

        # 4 화이트리스트다. 유효한 토큰이라도 등록돼 있지 않으면 거부한다.
        #
        #   관리자 등록 방식은 Supabase 를 붙일 때 새로 정한다 — 회원 행을 미리 만들어
        #   가짜 신원을 심는 대신 이메일 allowlist 쪽이 위조가 없다.
        admin = self.admin_repository.find_active_dashboard_admin_by_subject(
            "google",
            claims.oauth_subject,
        )
        if admin is not None:
            return admin

        raise AppException(DashboardErrorCode.DASHBOARD_FORBIDDEN)
