"""application · Helper — 방금 쓴 소속 한 건을 다시 읽어 결과로 옮긴다.

소속을 바꾸는 네 유스케이스(부여·수정·보관·소유이관)가 전부 같은 두 걸음을 밟는다 —
정본/원자 슬롯이 `Membership` **엔티티**를 돌려주고, 응답에는 엔티티에 없는
`store_name`·`store_status` 가 있다. 그 조인은 조회 포트
(`MembershipQueries.find_membership`)의 몫이라, 네 곳이 각자 `find_membership` 을 부르고
각자 None 을 처리하면 처리 방식이 갈린다. 그래서 한 함수로 둔다.

NOTE 이 파일은 2026-08-04 까지 `read_membership.py` 였다. 투영을 **만드는** 자리였기
때문인데, 만드는 일은 조회 어댑터로 가고 여기는 **읽어서 결과로 옮기는** 일만 남았다 —
이름이 하는 일과 어긋나 있었다.

NOTE **`MembershipView` 를 그대로 채널에 싣지 않는다.** View 는 저장소가 만들어 응용에
건네는 모양이고, 채널로 나가는 모양은 응용이 소유한다 — 필드가 같더라도 소유가 다르다
(은수 결정, 2026-08-04). 필드가 같은 동안 그 매핑은 `MembershipResult.of` 한 줄이고,
언젠가 화면이 요구하는 것과 저장소가 주는 것이 갈리면 그 한 줄만 벌어진다.

NOTE **읽기가 쓰기 트랜잭션 밖이다.** 전에는 저장소가 같은 `write_tx` 안에서
`fetch_membership` 을 불러 한 스냅샷이었다. 지금은 커밋 뒤라 그 사이에 매장 이름이 바뀌면
응답의 소속과 매장이 서로 다른 시점을 본다. 감수한다 — 표시값이고 뒤에 쓰기가 붙지
않는다(설계문서 "감수한 비용 — 원자성"). 감수하지 **않은** 자리는 `redeem` 이다: 그쪽은
반환이 세션의 입력이라 잠금을 쥔 채 읽은 행을 그대로 싣는다.
"""

from uuid import UUID

from app.common.error import AppException, MembershipErrorCode
from app.core.application.membership.result.membership_result import MembershipResult
from app.core.ports.queries.membership_queries import MembershipQueries


def read_membership(membership_queries: MembershipQueries, membership_id: UUID) -> MembershipResult:
    """방금 쓴 소속 한 건을 결과로 옮긴다.

    Args:
        membership_queries: 조회 포트.
        membership_id: 쓰기 슬롯이 돌려준 소속의 식별자.
    Raises:
        AppException: 커밋과 이 읽기 사이에 소속이 사라졌으면
            MembershipErrorCode.MEMBERSHIP_NOT_FOUND. `assert` 로 두지 않는 이유는
            실제로 열려 있는 창이기 때문이다 — `-O` 로 사라지는 단언에 타입 있는 응답을
            맡기지 않는다.
    Returns:
        매장 이름·상태를 조인한 소속 결과.
    """
    view = membership_queries.find_membership(membership_id)
    if view is None:
        raise AppException(MembershipErrorCode.MEMBERSHIP_NOT_FOUND)
    return MembershipResult.of(view)
