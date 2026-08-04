"""ports · Contract — 대시보드 사용자·멤버십 저장소 포트의 입출력 계약.

`MemberRepository`·`MembershipRepository`(2026-08-01 전에는 채널 이름을 단
`AdminMemberRepository`·`AdminMembershipRepository`)와 조회 포트 `MemberQueries`·`MembershipQueries` 가 회원 계정과
매장 멤버십을 조회·생성·수정·정지·소유권 이전할 때 오가는 값객체를 규정한다. 조회 결과
(`MemberView`·`MemberListView`·`MembershipView`)는 저장소→응용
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
class MembershipView:
    """저장소가 응용에 건네는 소속 한 건 — 매장을 조인한 투영.

    `Membership` 엔티티에 `store_name`·`store_status` 가 **없어서**(엔티티는 자기 한 행으로
    답하는 것만 진다) 정본이 아니라 조회 포트가 만든다.

    NOTICE **짝이 되는 `MembershipResult` 를 따로 두지 않는다.** `MemberView`/`MemberResult` 는
    담는 것이 달라서 갈랐지만(전자는 엔티티+조인분, 후자는 값객체를 푼 표시값), 소속에는
    엔티티도 값객체도 실리지 않아 둘의 필드가 **완전히 같아진다.** 그러면 쌍둥이 두 벌이
    생기고, 필드가 하나 늘 때 한쪽만 고치는 사고가 그 자리에서 난다. 그래서 응용은 이 View 를
    그대로 실어 보낸다(`MemberResult.memberships`).

    이름에서 채널(`Dashboard`)을 걷은 것은 2026-08-04 다 — 모바일이 같은 투영을 읽는 날
    그 이름이 거짓이 된다.
    """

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
    memberships: list[MembershipView]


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
    owner: MembershipView
    previous_owner: MembershipView | None
