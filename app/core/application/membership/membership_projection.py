"""쓰기 결과(소속 엔티티) → 화면 계약(매장 조인 투영).

소속을 바꾸는 네 유스케이스(부여·수정·보관·소유이관)가 전부 같은 두 걸음을 밟는다 —
정본/원자 슬롯이 `Membership` **엔티티**를 돌려주고, 응답 계약
(`DashboardMembership`)에는 엔티티에 없는 `store_name`·`store_status` 가 있다. 그 조인은
조회 포트(`MembershipQueries.find_membership`)의 몫이라, 네 곳이 각자 `find_membership` 을 부르고
각자 None 을 처리하면 처리 방식이 갈린다. 그래서 한 함수로 둔다.

⚠️ **읽기가 쓰기 트랜잭션 밖이다.** 전에는 저장소가 같은 `write_tx` 안에서
`fetch_membership` 을 불러 한 스냅샷이었다. 지금은 커밋 뒤라 그 사이에 매장 이름이 바뀌면
응답의 소속과 매장이 서로 다른 시점을 본다. 감수한다 — 표시값이고 뒤에 쓰기가 붙지
않는다(설계문서 "감수한 비용 — 원자성"). 감수하지 **않은** 자리는 `redeem` 이다: 그쪽은
반환이 세션의 입력이라 잠금을 쥔 채 읽은 행을 그대로 싣는다.
"""

from uuid import UUID

from app.common.error import AppException, MemberErrorCode
from app.core.ports.contracts.member import DashboardMembership
from app.core.ports.queries.membership_queries import MembershipQueries


def membership_projection(membership_queries: MembershipQueries, membership_id: UUID) -> DashboardMembership:
    """방금 쓴 소속 한 건을 화면 계약으로 옮긴다.

    Args:
        membership_queries: 조회 포트.
        membership_id: 쓰기 슬롯이 돌려준 소속의 식별자.
    Raises:
        AppException: 커밋과 이 읽기 사이에 소속이 사라졌으면
            MemberErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND. `assert` 로 두지 않는 이유는
            실제로 열려 있는 창이기 때문이다 — `-O` 로 사라지는 단언에 타입 있는 응답을
            맡기지 않는다.
    Returns:
        매장 이름·상태를 조인한 소속 투영.
    """
    projection = membership_queries.find_membership(membership_id)
    if projection is None:
        raise AppException(MemberErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND)
    return projection
