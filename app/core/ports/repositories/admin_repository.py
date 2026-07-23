"""대시보드 사용자·멤버십 저장소 포트 (driven/outbound 계약).

목적: 플랫폼 관리 대시보드가 다루는 사용자 계정과 매장 멤버십의 조회·생성·수정·정지·
      소유권 이전을 하나의 인터페이스로 규정한다. 구현은 outbound DB 어댑터가 맡는다.
핵심 책임:
  - DashboardUser / DashboardUserMembership 등 반환 DTO(값객체) 형태 고정
  - AdminUserRepository / AdminMembershipRepository Protocol로 회원 CRUD와
    멤버십·소유권 연산을 각각 별도 계약으로 선언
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
    # 소유권 이전 결과: 새 owner를 반환. previous_owner는 현재 항상 None이다
    # (기존 owner 강등은 이 연산 범위 밖 — 스키마상 다중 owner 허용). 필드는 API 계약상 유지.
    store_id: UUID
    owner: DashboardUserMembership
    previous_owner: DashboardUserMembership | None


class AdminUserRepository(Protocol):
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


class AdminMembershipRepository(Protocol):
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
