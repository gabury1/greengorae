"""application · Result — 토큰 발급 흐름이 채널 밖으로 내는 두 결말."""

from dataclasses import dataclass
from uuid import UUID

from app.core.ports.contracts.session import SessionContextView, SessionTokens


@dataclass(frozen=True)
class SessionIssuedResult:
    """세션이 열렸다 — 매장이 정해진 상태의 결과."""

    member_id: UUID  # 세션이 열린 회원의 식별자
    store_id: UUID  # 소속이 정해진 매장의 식별자
    store_role: str  # 그 매장에서의 역할 — StoreRole 어휘: owner/manager/staff/viewer
    membership_status: str  # 소속 상태 — MembershipStatus 어휘: active(살아있음)/archived(보관됨)
    access_token: str  # 15분. 매장·역할이 클레임에 박혀 있다
    refresh_token: str  # 60일. 다음 회전까지 클라이언트가 보관하는 값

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

    member_id: UUID  # 가입 토큰을 받은 회원의 식별자
    join_store_token: str  # 매장 합류(초대 코드 소비)에 쓰는 가입 토큰. 10분 유효


TokenIssueResult = SessionIssuedResult | StoreJoinRequiredResult
