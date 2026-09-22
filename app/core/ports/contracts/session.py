"""ports · Contract — 세션 판정에 쓰이는, 저장소·도메인이 만들어 응용에 건네는 값."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.core.domain.models.member.member import MemberStatus, OauthProvider
from app.core.domain.models.member.membership import Membership
from app.core.domain.models.store.enums.store_status import StoreStatus


@dataclass(frozen=True)
class SessionTokens:
    """도메인이 발행한 세션 토큰쌍 — 신원은 담지 않는다(발행자가 컨텍스트를 안 쥔다)."""

    access_token: str
    refresh_token: str


@dataclass(frozen=True)
class SessionMemberView:
    """세션을 열어도 되는지 판정하는 데 필요한 회원 값.

    **엔티티가 아닌 이유**: `Member` 는 `Email`·`Phone` 값객체를 세우며 복원한다 — 옛 값
    하나가 지금 규칙을 어기면 **로그인이 통째로 500** 이 된다. 조회 경로는 관대해야 한다.
    """

    id: UUID  # 회원 uuid7
    email: str | None  # 표시용. provider 가 안 주면 None(카카오가 그렇다)
    name: str | None  # 표시 이름
    oauth_provider: OauthProvider  # 로그인 수단
    # `withdrawn` 을 포함한다 — 은수 결정 2026-07-31. 여기를 다시 좁히면 탈퇴 회원 행에서 500 이 난다.
    status: MemberStatus  # 세 값 전부 올 수 있다
    withdrawn_at: datetime | None  # 탈퇴 시각. 안 했으면 None


@dataclass(frozen=True)
class SessionStoreView:
    """같은 판정에 필요한 매장 값.

    **엔티티가 아닌 이유**: `Store` 는 `StoreSchedule`(jsonb)을 파싱한다 — 세션 하나 여는 데
    치를 값이 아니다.
    """

    id: UUID  # 매장 uuid7
    name: str  # 표시 이름
    address: str  # 표시 주소
    status: StoreStatus  # `is_connectable` 로 세션 허용을 가른다


@dataclass(frozen=True)
class SessionContextView:
    """세션 판정의 입력 — (회원, 매장, 소속) 삼중항.

    NOTE **소속만 엔티티다.** `Membership` 엔티티를 그대로 써 `is_active()` 같은 술어를
    재사용한다. 회원·매장은 위 두 이유로 View 로 남는다.

    이름에 `Auth` 접두를 넣지 않는다 — 그건 **누가 쓰는지**를 말하지 무엇인지를 말하지
    않는다(`AdminQueries`·`DashboardMember` 와 같은 결함).
    """

    member: SessionMemberView
    store: SessionStoreView
    membership: Membership
