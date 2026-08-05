"""application · Usecase — 개발 전용. 소셜 로그인 없이 세션 토큰쌍을 받아 낸다.

지정한 멤버십(또는 개발용 기본 멤버십)으로 곧장 세션을 연다. 자격증명 검증이 통째로
빠지므로 **켜져 있으면 누구나 아무 매장의 세션을 얻는다** — 그래서 첫 문장이 게이트다.

- enabled 게이트 → 인자 조합으로 컨텍스트 확보 → 발급 서비스에 넘긴다.
- 판정은 짓지 않는다. 세션을 열어도 되는지는 `SessionTokenService` 가 부르는 게이트가 진다.
- 트랜잭션을 열지 않는다. 쓰기는 전부 포트 뒤에서 일어난다.
- NOTE **프로덕션 배포 전 제거 대상이다.** 지금은 `enabled` 기본값이 `False` 라 배선이
  명시적으로 켜야만 살아난다.
- NOTE `ensure_dev_membership_context` 는 이 포트에서 성격이 다른 슬롯이다 — 조회가 아니라
  `members`·`memberships`·`stores` 를 건드리는 dev 시드고, 자리가 미정이다(그쪽 docstring).
"""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, AuthErrorCode
from app.core.application.auth.helpers.session_builder import session_issued
from app.core.domain.services.auth.session_token_service import SessionTokenService
from app.core.ports.contracts.session import SessionIssued
from app.core.ports.queries.session_queries import SessionQueries
from app.core.ports.repositories.refresh_token_repository import RefreshTokenRepository


class DevAuthTokenUsecase:
    def __init__(
        self,
        refresh_token_repository: RefreshTokenRepository,
        session_queries: SessionQueries,
        session_token_service: SessionTokenService,
        *,
        enabled: bool = False,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.refresh_token_repository = refresh_token_repository
        self.session_queries = session_queries
        self.session_token_service = session_token_service
        # 기본값을 `False` 로 둔다 — 배선이 빠뜨렸을 때 열리는 쪽이 아니라 닫히는 쪽이 안전하다.
        self.enabled = enabled
        # 시각만 주입한다 — TTL·id 팩토리는 발급 서비스의 정책이라 그쪽 생성자가 진다.
        self.clock = clock

    def execute(self, *, member_id: UUID | None = None, store_id: UUID | None = None) -> SessionIssued:
        """개발용 세션 토큰쌍 한 벌. 꺼져 있으면 아무것도 하지 않고 거절한다.

        1. `enabled` 게이트. 여기서 막히면 조회도 발급도 일어나지 않는다.
        2. 인자 조합으로 멤버십 컨텍스트를 확보한다 — 셋으로 갈린다(아래 주석).
        3. `SessionTokenService.issue_session` 이 게이트·발급·refresh 행 교체를 진다.
        4. 신원을 얹어 결과로 세운다(`session_issued` 헬퍼).

        Args:
            member_id: `store_id` 와 짝으로만 뜻이 있다. 둘 다 없으면 기본 멤버십을 쓴다.
            store_id: 같은 규칙. 한쪽만 주는 것은 거절이다.
        Returns:
            토큰쌍에 신원(회원·매장·역할)을 얹은 결과.
        Raises:
            AppException: 꺼져 있으면 `AUTH_DEV_TOKEN_DISABLED`, 한쪽만 지정하면
                `AUTH_TOKEN_INVALID`. 지정한 소속이 없거나 열 수 없는 상태면 발급 서비스의
                게이트가 던진다.
        """
        # 1 운영 안전장치. 명시적으로 켜지 않으면 이 경로 자체가 없는 것과 같다.
        if not self.enabled:
            raise AppException(AuthErrorCode.AUTH_DEV_TOKEN_DISABLED)

        # 2 갈래 셋 — 둘 다 없으면 개발용 기본 멤버십(없으면 만든다), 한쪽만 있으면 반쪽짜리
        #   지정이라 거절, 둘 다 있으면 그 조합의 활성 소속을 조회한다.
        if member_id is None and store_id is None:
            context = self.refresh_token_repository.ensure_dev_membership_context()
        elif member_id is None or store_id is None:
            raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        else:
            context = self.session_queries.find_session_context(
                member_id,
                store_id,
            )

        # 3 소속 없는 갈래가 없다 — 개발용 발급은 seed 된 멤버십을 전제하므로, 컨텍스트가
        #   비면 가입 유도가 아니라 예외다(`issue_session` 의 게이트가 던진다).
        tokens = self.session_token_service.issue_session(context, now=self.clock())

        # 4 소셜 로그인·매장 합류와 같은 모양으로 낸다.
        return session_issued(context, tokens)
