"""회원·매장·소속·초대·리프레시토큰의 인증/조직 도메인 값객체."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.core.domain.models.member.membership import Membership
from app.core.domain.models.member.member import MemberStatus, OauthProvider
from app.core.domain.models.store.enums.store_status import StoreStatus


# 값 목록은 도메인 enum 이 소유한다 — 손으로 베끼면 갈린다(실제로 naver 가 도메인·DB 에만 있고 여기엔 없었다).
# StoreRole·MemberStatus·MembershipStatus·StoreStatus 도 같은 이유로 정본 StrEnum 을 그대로 쓴다.
# 전에는 넷 다 여기 Literal 로 다시 적혀 있었고, 그중 MemberStatus 가 실제로 갈려 있었다
# (정본 3값 vs 여기 2값 — withdrawn 누락).
OAuthProvider = OauthProvider


@dataclass(frozen=True)
class AuthMember:
    id: UUID
    email: str | None
    name: str | None
    oauth_provider: OAuthProvider
    # `withdrawn` 을 포함한다 — 은수 결정 2026-07-31. 조회 경로는 관대해야 한다(옛 값이 새 규칙을
    # 어기면 조회가 통째로 터진다). 여기를 다시 좁히면 탈퇴 회원 행에서 500 이 난다.
    status: MemberStatus
    withdrawn_at: datetime | None


@dataclass(frozen=True)
class AuthStore:
    id: UUID
    name: str
    address: str
    status: StoreStatus


@dataclass(frozen=True)
class AuthMembershipContext:
    """세션 판정에 필요한 (회원, 매장, 소속) 삼중항.

    NOTICE **소속만 엔티티다.** `AuthMembership` 이라는 읽기 모델이 있었는데 `Membership`
    엔티티와 필드가 사실상 같았다(시각 둘 차이) — 갈라 둘 이유가 없어 2026-08-05 에 걷었다.
    덤으로 `is_active()` 같은 술어를 그대로 쓸 수 있다.

    회원·매장은 읽기 모델로 남는다. 엔티티가 무겁고 **복원이 엄격해서다** — `Member` 는
    `Email`·`Phone` 값객체를 세우고 `Store` 는 `StoreSchedule`(jsonb)을 파싱한다.
    옛 값 하나가 지금 규칙을 어기면 **로그인이 통째로 500** 이 된다. 조회 경로는 관대해야 한다.
    """

    member: AuthMember
    store: AuthStore
    membership: Membership
