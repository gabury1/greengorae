"""소속 한 건이 응용을 떠나는 모양(`MembershipResult`)과, 쓰기 결과를 그 모양으로 옮기는 자리.

소속을 바꾸는 네 유스케이스(부여·수정·보관·소유이관)가 전부 같은 두 걸음을 밟는다 —
정본/원자 슬롯이 `Membership` **엔티티**를 돌려주고, 응답에는 엔티티에 없는
`store_name`·`store_status` 가 있다. 그 조인은 조회 포트
(`MembershipQueries.find_membership`)의 몫이라, 네 곳이 각자 `find_membership` 을 부르고
각자 None 을 처리하면 처리 방식이 갈린다. 그래서 한 함수로 둔다.

NOTICE **`MembershipView` 를 그대로 채널에 싣지 않는다.** View 는 저장소가 만들어 응용에
건네는 모양이고, 채널로 나가는 모양은 응용이 소유한다 — 필드가 같더라도 소유가 다르다
(은수 결정, 2026-08-04). 필드가 같은 동안 그 매핑은 `MembershipResult.of` 한 줄이고,
언젠가 화면이 요구하는 것과 저장소가 주는 것이 갈리면 그 한 줄만 벌어진다.

⚠️ **읽기가 쓰기 트랜잭션 밖이다.** 전에는 저장소가 같은 `write_tx` 안에서
`fetch_membership` 을 불러 한 스냅샷이었다. 지금은 커밋 뒤라 그 사이에 매장 이름이 바뀌면
응답의 소속과 매장이 서로 다른 시점을 본다. 감수한다 — 표시값이고 뒤에 쓰기가 붙지
않는다(설계문서 "감수한 비용 — 원자성"). 감수하지 **않은** 자리는 `redeem` 이다: 그쪽은
반환이 세션의 입력이라 잠금을 쥔 채 읽은 행을 그대로 싣는다.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.common.error import AppException, MemberErrorCode
from app.core.domain.models.member.enums.membership_status import MembershipStatus
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.ports.contracts.membership import MembershipView
from app.core.ports.queries.membership_queries import MembershipQueries


@dataclass(frozen=True)
class MembershipResult:
    """소속 한 건이 응용을 떠나 채널로 나가는 모양."""

    id: UUID  # 소속 uuid7
    member_id: UUID  # 소속된 회원
    store_id: UUID  # 소속된 매장
    store_name: str  # 조인해 실은 매장 이름 — 엔티티에는 없다
    store_status: str  # 조인해 실은 매장 상태
    store_role: StoreRole  # owner · manager · staff · viewer
    status: MembershipStatus  # active · archived(보관 — 되돌릴 수 있다)
    created_at: datetime  # 소속이 생긴 시각
    updated_at: datetime  # 마지막 전이 시각

    @classmethod
    def of(cls, view: MembershipView) -> "MembershipResult":
        """저장소가 준 View 를 채널로 나갈 모양으로 옮긴다.

        지금은 필드가 1:1 이다. **그래도 갈라 두는 이유**는 방향이 다르기 때문이다 — View 가
        바뀌는 사유(저장·조인)와 이 결과가 바뀌는 사유(화면이 무엇을 필요로 하나)가 같지 않다.
        """
        return cls(
            id=view.id,
            member_id=view.member_id,
            store_id=view.store_id,
            store_name=view.store_name,
            store_status=view.store_status,
            store_role=view.store_role,
            status=view.status,
            created_at=view.created_at,
            updated_at=view.updated_at,
        )


def membership_projection(
    membership_queries: MembershipQueries, membership_id: UUID
) -> MembershipResult:
    """방금 쓴 소속 한 건을 결과로 옮긴다.

    Args:
        membership_queries: 조회 포트.
        membership_id: 쓰기 슬롯이 돌려준 소속의 식별자.
    Raises:
        AppException: 커밋과 이 읽기 사이에 소속이 사라졌으면
            MemberErrorCode.MEMBERSHIP_NOT_FOUND. `assert` 로 두지 않는 이유는
            실제로 열려 있는 창이기 때문이다 — `-O` 로 사라지는 단언에 타입 있는 응답을
            맡기지 않는다.
    Returns:
        매장 이름·상태를 조인한 소속 결과.
    """
    view = membership_queries.find_membership(membership_id)
    if view is None:
        raise AppException(MemberErrorCode.MEMBERSHIP_NOT_FOUND)
    return MembershipResult.of(view)
