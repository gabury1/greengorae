"""application · Result — 토큰 발급 흐름이 채널 밖으로 내는 두 결말.

발급 흐름 셋(소셜 로그인 · 매장 합류 · 개발용 발급)이 같은 모양으로 낸다. 셋이 나눠 쓰므로
한 유스케이스 파일 안이 아니라 이 갈래의 `result/` 에 둔다(`membership/result` 와 같은 선).

- `SessionIssuedResult` — 매장이 정해졌다. 토큰쌍 + 신원.
- `StoreJoinRequiredResult` — 아직 소속이 없다. 세션 대신 가입 토큰.
- `TokenIssueResult` — 라우터가 둘을 갈라 다른 응답을 내기 위한 합.

NOTE **여기는 `ports/contracts/session.py` 가 아니다**(2026-08-07 에 옮겼다). 그 파일은
저장소·도메인이 **만들어 응용에 건네는** 모양(`SessionContextView`·`SessionTokens`)의
자리이고, 유스케이스가 **만들어 밖으로 내는** 모양은 응용이 소유한다(부품 카탈로그 §2).
"""

from dataclasses import dataclass
from uuid import UUID

from app.core.ports.contracts.session import SessionContextView, SessionTokens


@dataclass(frozen=True)
class SessionIssuedResult:
    """세션이 열렸다 — 매장이 정해진 상태의 결과."""

    member_id: UUID
    store_id: UUID
    store_role: str
    membership_status: str
    access_token: str
    refresh_token: str

    @classmethod
    def of(cls, context: SessionContextView, tokens: SessionTokens) -> "SessionIssuedResult":
        """통과한 컨텍스트와 발행된 토큰쌍을 한 결과로 합친다.

        도메인 발급기는 컨텍스트를 쥐지 않아 토큰 문자열만 돌려준다. 그 두 조각을 합치는 일이
        발급 흐름 셋에 똑같이 필요하다 — 각자 적으면 어느 필드를 싣는지가 갈린다.

        판정은 없다 — "이 세션을 열어도 되는가"는 도메인 서비스가 이미 걸렀다.
        """
        return cls(
            member_id=context.member.id,
            store_id=context.store.id,
            store_role=context.membership.store_role,
            membership_status=context.membership.status,
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
        )


@dataclass(frozen=True)
class StoreJoinRequiredResult:
    """아직 매장 소속이 없다 — 세션 대신 가입 토큰을 준다."""

    member_id: UUID
    join_store_token: str


TokenIssueResult = SessionIssuedResult | StoreJoinRequiredResult
