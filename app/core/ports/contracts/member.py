"""ports · Contract — 대시보드 사용자·멤버십 저장소 포트의 입출력 계약.

`MemberRepository`·`MembershipRepository`(2026-08-01 전에는 채널 이름을 단
`AdminMemberRepository`·`AdminMembershipRepository`)와 조회 포트 `MemberQueries`·`MembershipQueries` 가 회원 계정과
매장 멤버십을 조회·생성·수정·정지·소유권 이전할 때 오가는 값객체를 규정한다. 조회 결과
(`MemberView`·`MemberListView`·`DashboardMembership`)는 저장소→응용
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
class MemberView:
    """저장소가 응용에 건네는 회원 한 명 — 엔티티와, 엔티티로는 답 못 하는 소속 투영.

    **화면 모양이 아니다.** 화면으로 나가는 모양은 응용이 소유하는 Result 다
    (`application/member/get_member_usecase.MemberResult`). 여기서 갈라 두는 이유는 포트가
    응용보다 아래 층이라 Result 를 반환 타입으로 쓸 수 없기 때문이고, 그게 규율과도 맞는다 —
    **어댑터는 View 를 만들고 유스케이스가 Result 로 옮긴다.**
    """

    member: Member
    memberships: list[DashboardMembership]


@dataclass(frozen=True)
class MemberListView:
    # 페이지네이션용: 잘라낸 items와 전체 개수 total을 분리해 전달.
    items: list[MemberView]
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
    owner: DashboardMembership
    previous_owner: DashboardMembership | None
