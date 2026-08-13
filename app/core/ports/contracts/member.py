"""ports · View — 회원(member) 조회 투영.

`MemberRepository`(정본)와 `MemberQueries`(조회)가 회원을 읽고 고칠 때 올려 보내는 값객체를
규정한다. **둘 다 저장소 → 응용 한 방향**이라 Contract 의 좁혀진 갈래인 View 다 — 어댑터가
만들고 유스케이스가 받는다.

  MemberView       회원 한 명 — 엔티티 + 엔티티로는 답 못 하는 소속 투영
  MemberListView   그 목록 한 페이지 + 필터 적용 후 전체 건수

경계: **회원만 다룬다.** 소속 계약은 `membership.py` 소관이다.

**화면 모양은 여기 없다.** 회원이 채널로 나가는 모양은 응용이 소유하는 Result 다
(`application/member/get_member_usecase.MemberDetailResult`) — 포트가 응용보다 아래 층이라 반환
타입으로 못 쓰고, 규율과도 그게 맞는다: 어댑터는 View 를 만들고 유스케이스가 Result 로 옮긴다.

- 상태는 도메인 `MemberStatus` 를 그대로 쓴다. 그 enum 에는 `withdrawn` 값이 있고, 정본
  R 은 저장된 행을 상태와 무관하게 되살린다 — 좁힌 부분집합 타입을 쓰면 `withdrawn` 행을
  표현할 자리가 없어진다.
- 전부 frozen dataclass — 경계를 건너는 중 값이 바뀌지 않는다.
"""

from dataclasses import dataclass

from app.core.domain.models.member.member import Member
from app.core.ports.contracts.membership import MembershipView


@dataclass(frozen=True)
class MemberView:
    """저장소가 응용에 건네는 회원 한 명 — 엔티티와, 엔티티로는 답 못 하는 소속 투영.

    **화면 모양이 아니다.** 화면으로 나가는 모양은 응용이 소유하는 Result 다
    (`application/member/get_member_usecase.MemberDetailResult`). 여기서 갈라 두는 이유는 포트가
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
