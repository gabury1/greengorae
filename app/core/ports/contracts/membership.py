"""ports · Contract — 소속(membership) 포트의 입출력 계약.

`MembershipRepository`(정본)와 `MembershipQueries`(조회)가 소속을 만들고 고치고 읽을 때
오가는 값객체를 규정한다.

  MembershipView            저장소 → 응용 (매장을 조인한 투영)
  InitialMembership         응용 → 저장소 (회원 생성과 동시에 소속시킬 때의 입력)

경계: **소속만 다룬다.** 회원 계약은 `member.py` 소관이다 — 2026-08-04 전에는 둘이 한
      파일이었고, 그 전에는 조회 포트도 하나였다(`AdminQueries`). 같은 화면이 함께 쓴다는
      이유로 묶여 있던 것이라 도메인이 갈리자 파일도 갈렸다.

- 상태·역할은 Literal 로 좁혀 계약 자체가 허용값을 강제한다(타입 검사기가 오타·무효값 차단).
- 전부 frozen dataclass — 경계를 건너는 중 값이 바뀌지 않는다.

⚠️ **두 Literal 은 도메인 enum 을 손으로 베낀 것이다.** `MembershipRole` 은
   `domain.models.member.enums.store_role.StoreRole` 을, `MembershipStatus` 는
   `domain.models.member.enums.membership_status.MembershipStatus` 를 베꼈다. 이름에 아직
   `Dashboard` 가 붙어 있는 것도 그래서다 — 접두어를 걷으면 도메인 enum 과 이름이 부딪힌다.
   파생으로 바꾸는 것이 답인데, 그때 두 벌이 한 벌이 되므로 개명과 함께 해야 한다(미결).
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from typing import Literal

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
class DashboardInitialMembership:
    # 사용자 생성과 동시에 매장에 소속시킬 때 쓰는 입력 값객체(선택적).
    store_id: UUID
    store_role: DashboardMembershipRole
