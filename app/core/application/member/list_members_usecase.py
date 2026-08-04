"""회원 목록 조회 유스케이스.

목적: 대시보드 회원 목록을 조건(검색어·상태·매장)으로 좁혀 한 페이지 돌려준다.
핵심 책임: 조건을 조회 포트로 넘기고, 돌아온 View 를 Result 로 옮긴다.
주요 협력자: MemberQueries(조인·집계가 실린 목록 View 라 정본 포트가 아니다).

⚠️ 옛 docstring 은 *"목록은 조회 투영으로 바로 간다 — 건마다 엔티티를 세우면 얻는 것 없이
   비용만 늘고"* 라고 적고 있었는데, **어댑터는 행마다 `Member.model_validate` 로 엔티티를
   세운다.** 그래야 값객체가 표기를 한 벌로 모으고, 저장된 전화번호가 `010-1234-5678` 과
   `01012345678` 로 갈린 채 나가지 않는다. 주석이 실제와 반대였다(2026-08-04 에 고쳤다).
"""

from dataclasses import dataclass
from uuid import UUID

from app.core.application.member.result.member_detail_result import MemberDetailResult
from app.core.domain.models.member.member import MemberStatus
from app.core.ports.queries.member_queries import MemberQueries


@dataclass(frozen=True)
class MemberListResult:
    """회원 목록 한 페이지가 응용을 떠나는 모양."""

    items: list[MemberDetailResult]  # 잘라낸 한 페이지. 조건에 맞는 게 없으면 빈 리스트
    total: int  # **필터 적용 후** 전체 건수. `len(items)` 와 다르다(페이지가 잘렸으므로)


class ListMembersUsecase:
    def __init__(self, member_queries: MemberQueries):
        self.member_queries = member_queries

    def execute(
        self,
        *,
        query: str | None = None,
        status: MemberStatus | None = None,
        store_id: UUID | None = None,
        limit: int = 50,
    ) -> MemberListResult:
        """조건으로 좁힌 회원 목록 한 페이지.

        1. 조건을 조회 포트로 넘긴다. 필터·정렬·페이지네이션은 그쪽 SQL 이 진다.
        2. 돌아온 View 를 Result 로 옮긴다 — 화면에 무엇을 실을지는 응용이 정한다.

        Args:
            query: 검색어. 이메일·이름·전화번호를 부분일치로 훑는다.
            status: `"active"` · `"suspended"`. 없으면 안 거른다.
            store_id: 그 매장에 **활성 소속**이 있는 회원만.
            limit: 한 페이지 크기.
        Returns:
            잘라낸 페이지와 필터 적용 후 전체 건수.
        """
        view = self.member_queries.list_members(
            query=query,
            status=status,
            store_id=store_id,
            limit=limit,
        )
        return MemberListResult(
            items=[MemberDetailResult.of(item.member, item.memberships) for item in view.items],
            total=view.total,
        )
