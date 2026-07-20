#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model   [폴더: domain/models]
# 왜 이 레이어인가: 인증/조직 축의 순수 값객체 — 회원(AuthMember)·매장(AuthStore)·
#   소속(AuthMembership)과 그 묶음(AuthMembershipContext), 초대·리프레시토큰 값이다.
#   기술(DB/토큰/HTTP)이 뭐든 안 바뀌는 사업 개념의 핵이라 도메인에 산다. 도메인 서비스
#   (auth_policy)가 이 타입들 위에서 규칙을 판정하므로, 규칙과 데이터가 같은 레이어에 있게 한다.
#   (구 위치: ports/dto/auth.py — 데이터가 포트에 살던 것을 도메인으로 승격. 포트는 이제 재수출만.)
# 의존 규칙: 도메인은 아무것도 밖으로 import하지 않는다. 표준 라이브러리(dataclasses·datetime·
#   typing·uuid)만 쓰고 ports·application·adapters 어느 것도 참조하지 않는다.
# 경계 점검: ✅ 순수 frozen dataclass + Literal. I/O·프레임워크·인프라 참조 0. 화살표 안쪽 고립.
#═══════════════════════════════════════════════════════
"""인증/조직 도메인 값객체.

목적: 로그인·세션·매장연결 흐름이 주고받는 회원/매장/소속/초대/토큰의 불변 값을 고정한다.
핵심 책임:
  - AuthMember/AuthStore/AuthMembership: 회원·매장·소속의 최소 신원 값.
  - AuthMembershipContext: 세션 판정의 단위가 되는 (회원+매장+소속) 묶음.
  - AuthInvitation/StoreInvitationIssued/StoreInvitationRevoked/AuthRefreshToken: 초대·토큰 상태 값.
주요 협력자: domain.services.auth_policy(이 값들 위에서 허용/일치 규칙을 판정),
  ports.auth_repository(이 값들을 반환 타입으로 쓰는 저장소 계약), outbound 어댑터(ORM→이 값 변환).
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID


OAuthProvider = Literal["kakao", "google", "apple"]
StoreRole = Literal["owner", "manager", "staff", "viewer"]
MemberStatus = Literal["active", "suspended"]
MembershipStatus = Literal["active", "archived"]
StoreStatus = Literal["ACTIVE", "INACTIVE", "ONBOARDING", "ARCHIVED"]


@dataclass(frozen=True)
class AuthMember:
    id: UUID
    email: str | None
    name: str | None
    oauth_provider: OAuthProvider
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


@dataclass(frozen=True)
class AuthRefreshToken:
    id: UUID
    member_id: UUID
    expires_at: datetime
    revoked_at: datetime | None
