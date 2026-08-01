"""회원·매장·소속·초대·리프레시토큰의 인증/조직 도메인 값객체."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.core.domain.models.member.enums.membership_status import MembershipStatus
from app.core.domain.models.member.enums.store_role import StoreRole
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
class AuthMembership:
    id: UUID
    member_id: UUID
    store_id: UUID
    store_role: StoreRole
    status: MembershipStatus


@dataclass(frozen=True)
class AuthMembershipContext:
    member: AuthMember
    store: AuthStore
    membership: AuthMembership


@dataclass(frozen=True)
class AuthInvitation:
    id: UUID
    store_id: UUID
    invite_role: StoreRole
    expires_at: datetime
    revoked_at: datetime | None
    used_at: datetime | None


@dataclass(frozen=True)
class StoreInvitationIssued:
    store_id: UUID
    connection_key: str
    invite_role: StoreRole
    expires_at: datetime


@dataclass(frozen=True)
class StoreInvitationRevoked:
    store_id: UUID
    invite_role: StoreRole
    revoked_count: int


# ⚠️ **정본이 아니다. 리프레시 토큰의 정본은 엔티티
# `domain/models/auth/refresh_token.RefreshToken` 이다.**
# 이것은 그 엔티티의 옛 자리를 대신 지키던 읽기 모델이고, `created_at` 이 없으며 만료·폐기·
# 소유자 대조 판정도 없다(그 판정들이 usecase 에 원시 비교로 복제돼 있던 원인이다).
# 2026-08-01 `AuthRepository` 정본 전환에서 포트가 엔티티를 주고받게 되면서
# **프로덕션 소비자가 0이 됐다.** 남아 있는 것은 재수출 표면
# (`ports/dto/auth.py` · `ports/dto/__init__.py` · `domain/models/auth/__init__.py` 의
# `__all__`)과 그 표면을 재는 테스트뿐이다.
# 세는 명령: `grep -rn "AuthRefreshToken" --include=*.py app`
# 이 판에서 지우지 않은 이유는 그 재수출 표면이 동시에 도는 Member/Membership 갈래와
# 겹쳐서다 — 표면을 건드리면 두 갈래가 같은 줄에서 충돌한다. 지우는 것은 그 갈래들이
# 착지한 뒤의 별건이다. **새 코드는 이 타입을 쓰지 마라.**
@dataclass(frozen=True)
class AuthRefreshToken:
    id: UUID
    member_id: UUID
    expires_at: datetime
    revoked_at: datetime | None
