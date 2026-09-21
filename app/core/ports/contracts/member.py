"""ports · View — 회원(member) 조회 투영."""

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
