"""초대코드 매장 합류 유스케이스.

목적: 조인 스토어 토큰과 초대코드를 받아 회원을 매장 멤버십에 합류시키고,
      로그인 상태를 여는 세션 토큰 쌍을 발급한다.
핵심 책임: 토큰 검증 → 멤버십 생성 → 세션 허용 확인 → 토큰 발급 → 감사 로깅의 조율.
주요 협력자:
  - RedeemStoreInvitationUsecase: 초대코드 소진 + 소속 생성의 **트랜잭션**을 진다.
    2026-08-02 전까지는 원자 `StoreInvitationRepository.redeem` 이었고, 그 전에는
    `MemberRepository.use_invitation_to_create_membership` 이었다. 이 파일이 그 조율을
    직접 이고 있지 않은 이유는 하는 일이 다르기 때문이다 — 여기는 **세션 발급**이고
    거기는 **초대 한 장의 소비**다(그쪽 모듈 docstring).
  - 포트 AuthRepository: 리프레시 토큰 저장(발급 헬퍼 내부).
  - 포트 TokenIssuer/TokenVerifier: 조인 토큰 검증 및 세션 토큰 서명.
  - domain/services/auth_service.issue_session_tokens: 세션 허용 판정·토큰 발급·리프레시 저장 위임.
"""

import logging

from app.common.clock import utc_now
from app.core.application.auth.helpers.session_builder import session_issued
from app.core.application.auth.redeem_store_invitation_usecase import (
    RedeemStoreInvitationUsecase,
)
from app.core.domain.services.auth_service import ACCESS_TOKEN_TTL, REFRESH_TOKEN_TTL, issue_session_tokens
from app.core.ports.repositories.auth_repository import AuthRepository
from app.core.ports.external.auth_token import TokenIssuer, TokenVerifier
from app.core.ports.unit_of_work import UnitOfWork

logger = logging.getLogger(__name__)


# TODO : 멤버쉽 도메인으로 이관
class JoinStoreUsecase:
    def __init__(
        self,
        redeem_store_invitation_usecase: RedeemStoreInvitationUsecase,
        auth_repository: AuthRepository,
        token_service: TokenIssuer | TokenVerifier,
        unit_of_work: UnitOfWork,
        *,
        # clock/token_id_factory/ttl은 부작용원(시간·랜덤·정책)을 인자로 주입 —
        # 유스케이스를 결정론적으로 테스트 가능하게 하려는 의도.
        clock=utc_now,
        token_id_factory=None,
        access_token_ttl=ACCESS_TOKEN_TTL,
        refresh_token_ttl=REFRESH_TOKEN_TTL,
    ):
        # 초대코드 소진·소속 생성은 소비 유스케이스, 리프레시 토큰 저장은 auth 저장소가 담당.
        self.redeem_store_invitation_usecase = redeem_store_invitation_usecase
        self.auth_repository = auth_repository
        self.token_service = token_service
        self.unit_of_work = unit_of_work
        self.clock = clock
        self.token_id_factory = token_id_factory
        self.access_token_ttl = access_token_ttl
        self.refresh_token_ttl = refresh_token_ttl

    # req 는 원시값으로 받는다(HTTP DTO 를 모른다) — 라우터가 join_store_token/invite_code 를 풀어 넘긴다.
    def execute(self, *, join_store_token: str, invite_code: str):
        # 1) 조인 토큰을 신뢰 가능한 member_id로 환원(위조/만료 검증은 토큰 서비스 책임).
        claims = self.token_service.verify_join_store_token(join_store_token)
        now = self.clock()
        # 2) 초대코드 소진과 소속 생성은 소비 유스케이스에 위임 — 트랜잭션 경계는 그쪽의
        #    `UnitOfWork` 가 진다. `now` 는 초대 소진 시각·소속 엔티티에 쓰이고
        #    `memberships` 의 시각 두 컬럼은 DB 시계를 받는다(그쪽 포트 docstring).
        #    여기서 한 번 읽어 아래 토큰 발급과 같은 시각을 쓴다.
        context = self.redeem_store_invitation_usecase.execute(
            code=invite_code,
            member_id=claims.member_id,
            now=now,
        )
        # 3) 검증·발급은 단일 진입점에 맡긴다. 방금 만든 컨텍스트를 그대로 넘겨 재조회를 아끼고,
        #    무엇보다 **어느 매장인지 확정된 상태**를 유지한다 — 활성 멤버십이 여럿일 수 있어
        #    member_id 만으로 다시 고르면 방금 가입한 매장이 아닐 수 있다(20260728_0001).
        #    바로 위에서 멤버십을 확보했으므로 소속 없는 갈래가 없다.
        #
        # ⚠️ **초대 소비 트랜잭션이 닫힌 뒤에 연다.** 위 2)가 자기 UoW 를 열고 닫았고,
        # 중첩은 포트가 RuntimeError 로 거절한다. 그래서 이 둘은 여전히 두 트랜잭션이다 —
        # 초대는 소진됐는데 refresh 행이 없는 창이 남는다(초벌 발견, 이 판 밖).
        with self.unit_of_work:
            tokens = issue_session_tokens(
                self.auth_repository,
                self.token_service,
                context,
                now=now,
                token_id_factory=self.token_id_factory,
                access_token_ttl=self.access_token_ttl,
                refresh_token_ttl=self.refresh_token_ttl,
            )
        result = session_issued(context, tokens)

        logger.info(
            "초대코드로 매장 합류",
            extra={
                "_obs": {
                    "event": "auth_store_joined",
                    "log_group": "audit",  # 합류는 보안 감사 대상 이벤트로 분류.
                    "payload": {
                        "member_id": str(result.member_id),
                        "store_id": str(result.store_id),
                        "store_role": result.store_role,
                    },
                }
            },
        )
        return result
