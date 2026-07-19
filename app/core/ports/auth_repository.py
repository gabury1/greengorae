#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Ports · 계약   [폴더: ports]
# 왜 이 레이어인가: 인증/멤버십/초대/리프레시토큰 영속화가 '무엇을' 해야 하는지를
#   AuthRepository Protocol로 계약만 선언한다(모든 메서드 본문이 `...`, 구현 0).
#   함께 있는 @dataclass들은 도메인이 포트를 넘나들 때 주고받는 순수 값객체(불변)로,
#   SQLAlchemy 모델·응답스키마가 아니라 계약의 데이터 형태를 못박는 역할이다.
#   실제 DB/ORM 구현은 이 포트를 구현하는 Outbound 어댑터가 담당한다(의존성 역전의 축).
# 의존 규칙: ports는 순수 계약 — 표준 라이브러리(typing/dataclasses/uuid/datetime)만 쓰고
#   adapters·application·fastapi·sqlalchemy를 절대 import하지 않는다. domain은 이 계약을 향해 안쪽으로만 의존.
# 경계 점검: ✅ import는 dataclasses/datetime/typing/uuid 표준뿐 — 인프라·프레임워크 참조 0,
#   AuthRepository는 Protocol 정의만이고 어떤 구체 클래스도 참조하지 않아 계약 순수성 준수.
#═══════════════════════════════════════════════════════
"""인증·멤버십 영속화 포트(계약).

목적: OAuth 로그인, 멤버십 컨텍스트 조회, 초대 발급/사용/회수, 리프레시 토큰
발급·회전·회수에 필요한 저장소 연산을 인터페이스로 정의한다.

핵심 책임:
- AuthRepository Protocol: 애플리케이션 유스케이스(로그인/초대/토큰 회전 등)가 의존하는
  드리븐 포트. 구현은 이 계약을 만족하는 Outbound 어댑터(DB)가 제공한다.
- Auth* / Store* dataclass: 포트 경계를 오가는 불변 값객체. ORM 엔티티를 노출하지 않고
  안쪽 레이어가 다룰 최소 형태만 노출한다.

주요 협력자: 이 포트를 '구현'하는 DB 어댑터(Outbound), 이 포트를 '소비'하는
인증 관련 애플리케이션 유스케이스. 이 파일 자신은 협력자를 import하지 않는다(계약이므로).
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable
from uuid import UUID


# 허용값을 Literal로 못박아 계약 수준에서 유효 상태를 강제(오타·잘못된 문자열을 타입검사로 차단).
# 주의: StoreStatus만 대문자 표기 — DB의 store status enum 표기를 그대로 반영한 것으로 추정되며,
#       나머지 소문자 Literal들과 대소문자 규약이 다르니 어댑터 매핑 시 혼동 주의.
OAuthProvider = Literal["kakao", "google", "apple"]
StoreRole = Literal["owner", "manager", "staff", "viewer"]
MemberStatus = Literal["active", "suspended"]
MembershipStatus = Literal["active", "archived"]
StoreStatus = Literal["ACTIVE", "INACTIVE", "ONBOARDING", "ARCHIVED"]


# frozen=True: 포트 경계를 넘는 값객체는 불변이어야 안쪽 레이어가 상태를 몰래 바꿀 수 없다.
@dataclass(frozen=True)
class AuthMember:
    id: UUID
    email: str | None
    name: str | None
    oauth_provider: OAuthProvider
    status: MemberStatus
    withdrawn_at: datetime | None  # None이면 탈퇴 이력 없음(활성 회원 판정에 사용)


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
    # 회원·매장·멤버십을 한 번에 묶어 유스케이스가 세 번 조회하지 않게 하는 집합체 뷰.
    member: AuthMember
    store: AuthStore
    membership: AuthMembership


@dataclass(frozen=True)
class AuthInvitation:
    id: UUID
    store_id: UUID
    invite_role: StoreRole
    expires_at: datetime
    revoked_at: datetime | None  # revoked_at/used_at 둘 다 None + 미만료여야 사용 가능한 초대
    used_at: datetime | None


@dataclass(frozen=True)
class StoreInvitationIssued:
    # 초대 '발급' 결과 뷰 — 어댑터가 만든 connection_key를 유스케이스에 되돌려준다.
    store_id: UUID
    connection_key: str
    invite_role: StoreRole
    expires_at: datetime


@dataclass(frozen=True)
class StoreInvitationRevoked:
    # 초대 '회수' 결과 뷰 — 몇 건이 무효화됐는지(revoked_count) 보고.
    store_id: UUID
    invite_role: StoreRole
    revoked_count: int


@dataclass(frozen=True)
class AuthRefreshToken:
    id: UUID
    member_id: UUID
    expires_at: datetime
    revoked_at: datetime | None  # 회전/회수 시 채워짐 — 재사용 감지·무효화 판정 근거


@runtime_checkable  # isinstance()로 구현체가 이 프로토콜을 만족하는지 런타임 확인 가능(주로 DI 검증·테스트용)
class AuthRepository(Protocol):
    def find_or_create_member_by_oauth(
        self,
        oauth_provider: OAuthProvider,
        oauth_subject: str,
        email: str | None,
        name: str | None,
        email_verified: bool = False,
    ) -> AuthMember: ...

    def find_active_membership_context_by_member_id(
        self,
        member_id: UUID,
    ) -> AuthMembershipContext | None: ...

    def find_active_membership_context_by_member_id_and_store_id(
        self,
        member_id: UUID,
        store_id: UUID,
    ) -> AuthMembershipContext | None: ...

    # 개발 환경 전용 우회 — 실제 초대/OAuth 없이 멤버십 컨텍스트를 확보한다.
    # 계약에 노출돼 있으나 어댑터 구현이 prod에서 막혀야 할 위험 지점(경계 밖 정책 주의).
    def ensure_dev_membership_context(self) -> AuthMembershipContext: ...

    def use_invitation_to_create_membership(
        self,
        member_id: UUID,
        invite_code: str,
    ) -> AuthMembershipContext: ...

    def create_store_invitation(
        self,
        store_id: UUID,
        connection_key: str,
        invite_role: StoreRole,
        expires_at: datetime,
        created_by_member_id: UUID | None,
    ) -> None: ...

    # 반환 int = 실제로 무효화된 활성 초대 건수(멱등 호출 시 0일 수 있음).
    def revoke_active_store_invitation(
        self,
        store_id: UUID,
        invite_role: StoreRole,
    ) -> int: ...

    def create_refresh_token(
        self,
        token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken: ...

    def find_refresh_token(self, token_id: UUID) -> AuthRefreshToken | None: ...

    # 회전: 현재 토큰을 무효화하고 next 토큰을 원자적으로 발급 — 리프레시 토큰 재사용 공격 방어의 핵.
    def rotate_refresh_token(
        self,
        current_token_id: UUID,
        next_token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken: ...

    def revoke_refresh_token(self, token_id: UUID) -> None: ...
