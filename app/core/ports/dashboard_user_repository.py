# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Ports · 계약   [폴더: ports]
# 왜 이 레이어인가: 대시보드 사용자/멤버십 영속화 계약을 '정의'만 한다.
#   DashboardUserRepository는 Protocol(메서드 바디 전부 ...)로 인터페이스만 선언하고,
#   함께 있는 dataclass들은 그 계약이 주고받는 순수 값객체(반환 DTO)다. 구현·I/O 0.
#   application/도메인이 "어떤 저장소가 필요한지"를 이 형태로 요구하고, 실제 DB 어댑터는
#   바깥(outbound)에서 이걸 구현해 꽂는다 → 의존성 역전의 축.
# 의존 규칙: ports는 순수 계약. domain/표준 typing만 참조하고 어댑터·프레임워크·인프라는 몰라야 함.
# 경계 점검: ✅ import는 dataclasses/datetime/typing/uuid 표준뿐 — sqlalchemy·fastapi·adapters 참조 없음.
#   Protocol 메서드는 모두 선언만(구현 없음)이라 계약 역할을 정확히 지킴.
# ═══════════════════════════════════════════════════════
"""대시보드 사용자·멤버십 저장소 포트 (driven/outbound 계약).

목적: 플랫폼 관리 대시보드가 다루는 사용자 계정과 매장 멤버십의 조회·생성·수정·정지·
      소유권 이전을 하나의 인터페이스로 규정한다. 구현은 outbound DB 어댑터가 맡는다.
핵심 책임:
  - DashboardUser / DashboardUserMembership 등 반환 DTO(값객체) 형태 고정
  - DashboardUserRepository Protocol로 저장소가 제공해야 할 연산 목록 선언
주요 협력자: 이 포트를 '요구'하는 쪽은 application 유스케이스(사용자 관리),
      이 포트를 '구현'하는 쪽은 core/adapters의 DB(예: SQLAlchemy) 저장소 어댑터.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID


# 상태·역할을 Literal로 좁혀 계약 자체가 허용값을 강제(타입 검사기가 오타/무효값 차단).
DashboardMemberStatus = Literal["active", "suspended"]
DashboardMembershipRole = Literal["owner", "manager", "staff", "viewer"]
DashboardMembershipStatus = Literal["active", "archived"]


@dataclass(frozen=True)
class DashboardUserMembership:
    id: UUID
    member_id: UUID
    store_id: UUID
    store_name: str
    store_status: str
    store_role: DashboardMembershipRole
    status: DashboardMembershipStatus
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class DashboardUser:
    id: UUID
    email: str | None
    name: str
    phone: str | None
    oauth_provider: str | None
    is_platform_admin: bool
    status: DashboardMemberStatus
    withdrawn_at: datetime | None
    created_at: datetime
    updated_at: datetime
    memberships: list[DashboardUserMembership]


@dataclass(frozen=True)
class DashboardUserList:
    # 페이지네이션용: 잘라낸 items와 전체 개수 total을 분리해 전달.
    items: list[DashboardUser]
    total: int


@dataclass(frozen=True)
class DashboardInitialMembership:
    # 사용자 생성과 동시에 매장에 소속시킬 때 쓰는 입력 값객체(선택적).
    store_id: UUID
    store_role: DashboardMembershipRole


@dataclass(frozen=True)
class DashboardOwnerTransfer:
    # 소유권 이전 결과: 새 owner와, 있었다면 강등된 previous_owner를 함께 반환.
    store_id: UUID
    owner: DashboardUserMembership
    previous_owner: DashboardUserMembership | None


class DashboardUserRepository(Protocol):
    def list_users(
        self,
        *,
        query: str | None = None,
        status: DashboardMemberStatus | None = None,
        store_id: UUID | None = None,
        limit: int = 50,
    ) -> DashboardUserList: ...

    def get_user(self, member_id: UUID) -> DashboardUser | None: ...

    def create_user(
        self,
        *,
        email: str,
        name: str,
        phone: str | None,
        is_platform_admin: bool,
        membership: DashboardInitialMembership | None = None,
    ) -> DashboardUser: ...

    # fields를 열린 dict로 받는 부분 수정 계약 — 무엇을 바꿀지는 호출측(유스케이스)이 결정.
    def update_user(self, member_id: UUID, fields: dict) -> DashboardUser | None: ...

    def suspend_user(self, member_id: UUID) -> DashboardUser | None: ...

    def list_memberships(self, member_id: UUID) -> list[DashboardUserMembership] | None: ...

    # 이미 archived된 멤버십이면 되살리고, 없으면 새로 만드는 멱등적 연산(중복 소속 방지).
    def create_or_reactivate_membership(
        self,
        *,
        member_id: UUID,
        store_id: UUID,
        store_role: DashboardMembershipRole,
    ) -> DashboardUserMembership: ...

    def update_membership(
        self,
        *,
        member_id: UUID,
        membership_id: UUID,
        fields: dict,
    ) -> DashboardUserMembership | None: ...

    def archive_membership(
        self,
        *,
        member_id: UUID,
        membership_id: UUID,
    ) -> DashboardUserMembership | None: ...

    def transfer_store_owner(
        self,
        *,
        store_id: UUID,
        member_id: UUID,
    ) -> DashboardOwnerTransfer: ...
