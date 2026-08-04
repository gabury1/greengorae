"""ports · Contract — 대시보드 사용자·멤버십 저장소 포트의 입출력 계약.

`MemberRepository`·`MembershipRepository`(2026-08-01 전에는 채널 이름을 단
`AdminMemberRepository`·`AdminMembershipRepository`)와 조회 포트 `MemberQueries`·`MembershipQueries` 가 회원 계정과
매장 멤버십을 조회·생성·수정·정지·소유권 이전할 때 오가는 값객체를 규정한다. 조회 결과
(`DashboardMember`·`DashboardMembership`·`DashboardMemberList`)는 저장소→응용
방향이고, 생성 시 넘기는 `DashboardInitialMembership`은 응용→저장소, 소유권
이전 결과 `DashboardOwnerTransfer`는 다시 저장소→응용 방향이다.

- 상태·역할은 Literal로 좁혀 계약 자체가 허용값을 강제한다(타입 검사기가 오타·무효값 차단).
- `DashboardOwnerTransfer.previous_owner`는 항상 None이다 — 기존 owner 강등은 이
  연산 범위 밖(스키마상 다중 owner 허용)이나 필드는 API 계약상 유지한다.
- 전부 frozen dataclass — 경계를 건너는 중 값이 바뀌지 않는다.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from app.core.domain.models.member.member import Member


DashboardMemberStatus = Literal["active", "suspended"]
DashboardMembershipRole = Literal["owner", "manager", "staff", "viewer"]
DashboardMembershipStatus = Literal["active", "archived"]


@dataclass(frozen=True)
class DashboardMembership:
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
class DashboardMember:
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
    memberships: list[DashboardMembership]


@dataclass(frozen=True)
class DashboardMemberList:
    # 페이지네이션용: 잘라낸 items와 전체 개수 total을 분리해 전달.
    items: list[DashboardMember]
    total: int


@dataclass(frozen=True)
class DashboardInitialMembership:
    # 사용자 생성과 동시에 매장에 소속시킬 때 쓰는 입력 값객체(선택적).
    store_id: UUID
    store_role: DashboardMembershipRole


def dashboard_member_of(member: Member, memberships: list[DashboardMembership]) -> DashboardMember:
    """회원 엔티티 + 이미 조회된 소속 투영 → 화면 계약.

    **이 매핑의 자리가 하나여야 하는 이유.** 회원을 화면 모양으로 옮기는 경로가 셋이다 —
    목록 조회(`postgres_member_queries.list_members`), 단건 조회, 그리고 쓰기 응답
    (PATCH/DELETE `/users/{id}`). 셋이 각자 필드를 나열하면 필드가 하나 늘 때 한 곳만 고치는
    사고가 난다.

    엔티티를 그대로 응답에 싣지는 않는다 — 필요한 것만 골라 옮긴다(Entity 부품 §6). 값객체는
    표기 한 벌로 풀어서 넣는다(전에는 행 값을 그대로 실어 저장된 전화번호가 `010-1234-5678`
    과 `01012345678` 로 갈린 채 나갔고 목록 검색이 그걸 못 찾았다).

    소속은 **인자로 받는다.** 이 함수는 DB 를 모른다 — 소속 목록은 조회 포트
    (`MembershipQueries.list_memberships`)가 매장을 조인해 만든다(`Membership` 엔티티에
    `store_name`·`store_status` 가 없다).
    """
    return DashboardMember(
        id=member.id,
        email=member.email.value if member.email else None,
        name=member.name,
        phone=member.phone.value if member.phone else None,
        oauth_provider=member.oauth_provider.value,
        is_platform_admin=member.is_platform_admin,
        status=member.status.value,
        withdrawn_at=member.withdrawn_at,
        created_at=member.created_at,
        updated_at=member.updated_at,
        memberships=memberships,
    )


@dataclass(frozen=True)
class DashboardOwnerTransfer:
    # 소유권 이전 결과: 새 owner를 반환. previous_owner는 현재 항상 None이다
    # (기존 owner 강등은 이 연산 범위 밖 — 스키마상 다중 owner 허용). 필드는 API 계약상 유지.
    store_id: UUID
    owner: DashboardMembership
    previous_owner: DashboardMembership | None
