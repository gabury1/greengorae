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

    def get_user(self, member_id: UUID) -> DashboardUser | None:
        """Returns:
        대상 회원을 찾지 못하면 None(예외를 던지지 않는다).
        """
        ...

    def create_user(
        self,
        *,
        email: str,
        name: str,
        phone: str | None,
        is_platform_admin: bool,
        membership: DashboardInitialMembership | None = None,
    ) -> DashboardUser:
        """Raises:
        AppException: 이메일이 이미 사용 중이면 DashboardErrorCode.DASHBOARD_USER_EMAIL_TAKEN.
            `membership`으로 초기 소속을 함께 만들 때, 대상 매장이 없으면
            StoreErrorCode.STORE_NOT_FOUND, 매장이 있어도 연결 가능한 운영 상태
            (ACTIVE/ONBOARDING)가 아니거나 소속 저장이 충돌하면
            DashboardErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT.
        """
        ...

    # fields를 열린 dict로 받는 부분 수정 계약 — 무엇을 바꿀지는 호출측(유스케이스)이 결정.
    def update_user(self, member_id: UUID, fields: dict) -> DashboardUser | None:
        """Raises:
            AppException: `fields`가 비었거나 허용된 컬럼(email/name/phone/is_platform_admin/
                status)이 하나도 없으면 DashboardErrorCode.DASHBOARD_INVALID_USER_PAYLOAD.
                email을 바꿔 이미 다른 회원이 쓰는 값이 되면
                DashboardErrorCode.DASHBOARD_USER_EMAIL_TAKEN. status를 suspended로
                바꾸는 전이가 이 회원을 어느 매장의 마지막 활성 owner로 남기면
                DashboardErrorCode.DASHBOARD_LAST_OWNER_FORBIDDEN.
        Returns:
            대상 회원을 찾지 못하면 None.
        """
        ...

    def suspend_user(self, member_id: UUID) -> DashboardUser | None:
        """Raises:
            AppException: 이 회원을 정지하면 그 회원이 속한 매장에 활성 owner가 하나도
                남지 않으면 DashboardErrorCode.DASHBOARD_LAST_OWNER_FORBIDDEN.
        Returns:
            대상 회원을 찾지 못하면 None.
        """
        ...


class AdminMembershipRepository(Protocol):
    def list_memberships(self, member_id: UUID) -> list[DashboardUserMembership] | None:
        """Returns:
        회원 자체가 없으면 None. 회원은 있지만 소속이 없으면 빈 리스트(둘을 구분한다).
        """
        ...

    # 이미 archived된 멤버십이면 되살리고, 없으면 새로 만드는 멱등적 연산(중복 소속 방지).
    def create_or_reactivate_membership(
        self,
        *,
        member_id: UUID,
        store_id: UUID,
        store_role: DashboardMembershipRole,
    ) -> DashboardUserMembership:
        """Raises:
        AppException: 회원이 active·미탈퇴 상태가 아니면
            DashboardErrorCode.DASHBOARD_USER_NOT_FOUND. 매장이 없으면
            StoreErrorCode.STORE_NOT_FOUND. 매장이 있어도 연결 가능한 운영 상태
            (ACTIVE/ONBOARDING)가 아니거나 DB 제약 충돌이 나면
            DashboardErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT. 회원이 이미 다른
            매장에 활성 소속을 가졌으면
            DashboardErrorCode.DASHBOARD_MEMBER_ALREADY_ACTIVE_IN_STORE. 이
            매장에 이미 활성 소속이 있는데 요청 역할이 그것과 다르면
            DashboardErrorCode.DASHBOARD_ACTIVE_MEMBERSHIP_ROLE_CONFLICT.
        """
        ...

    def update_membership(
        self,
        *,
        member_id: UUID,
        membership_id: UUID,
        fields: dict,
    ) -> DashboardUserMembership | None:
        """Raises:
            AppException: `fields`가 비었으면 DashboardErrorCode.DASHBOARD_INVALID_USER_PAYLOAD.
                이 소속이 활성 owner인 상태에서 벗어나는(강등 또는 비활성화) 변경이 매장에
                활성 owner를 하나도 안 남기면 DashboardErrorCode.DASHBOARD_LAST_OWNER_FORBIDDEN.
                비활성 상태에서 active로 재활성화하는 경우, 회원이 active·미탈퇴가 아니면
                DashboardErrorCode.DASHBOARD_USER_NOT_FOUND, 소속의 매장이 없으면
                StoreErrorCode.STORE_NOT_FOUND, 매장이 연결 가능한 운영 상태가 아니거나
                DB 제약 충돌이면 DashboardErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT, 회원이
                이미 다른 매장에 활성 소속이 있으면
                DashboardErrorCode.DASHBOARD_MEMBER_ALREADY_ACTIVE_IN_STORE.
        Returns:
            대상 소속(membership_id·member_id로 특정)을 찾지 못하면 None.
        """
        ...

    def archive_membership(
        self,
        *,
        member_id: UUID,
        membership_id: UUID,
    ) -> DashboardUserMembership | None:
        """`update_membership(fields={"status": "archived"})`로 위임하는 상태 전이라
        같은 규칙을 따른다.

        Raises:
            AppException: 이 아카이브가 매장에 활성 owner를 하나도 안 남기면
                DashboardErrorCode.DASHBOARD_LAST_OWNER_FORBIDDEN.
        Returns:
            대상 소속을 찾지 못하면 None.
        """
        ...

    def transfer_store_owner(
        self,
        *,
        store_id: UUID,
        member_id: UUID,
    ) -> DashboardOwnerTransfer:
        """Raises:
        AppException: 새 owner가 될 회원이 active·미탈퇴가 아니면
            DashboardErrorCode.DASHBOARD_USER_NOT_FOUND. 매장이 없으면
            StoreErrorCode.STORE_NOT_FOUND. 매장이 연결 가능한 운영 상태가
            아니면 DashboardErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT. 그 회원이
            이미 다른 매장에 활성 소속이 있으면
            DashboardErrorCode.DASHBOARD_MEMBER_ALREADY_ACTIVE_IN_STORE. DB 제약
            충돌이 나면 DashboardErrorCode.DASHBOARD_OWNER_TRANSFER_CONFLICT.
        """
        ...
