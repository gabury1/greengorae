"""application · Usecase — 대시보드 회원 목록을 조건(검색어·상태·매장)으로 좁혀 한 페이지 돌려준다.

조건을 조회 포트로 넘기고, 돌아온 View 를 한 페이지 분량의 Result 로 옮긴다.

- 조건을 조회 포트로 넘기고, 돌아온 View 를 Result 로 옮긴다. 필터·정렬·페이지네이션은
  그쪽 SQL 이 진다.
- 규칙을 맡길 도메인 서비스가 없다. 목록 조회는 `MemberQueries`(조인·집계가 실린 목록
  View 라 정본 포트가 아니다)가 쥔다.
- 트랜잭션을 열지 않는다. 조회뿐이다.
- NOTE 어댑터는 행마다 `Member.model_validate` 로 엔티티를 세운다 — 그래야 값객체가
  표기를 한 벌로 모으고, 저장된 전화번호가 `010-1234-5678` 과 `01012345678` 로 갈린
  채 나가지 않는다.
"""

from uuid import UUID

from app.core.application.member.result.member_detail_result import MemberDetailResult
from pydantic import BaseModel, ConfigDict, ValidationError

from app.core.domain.models.member.member import MemberStatus, Phone
from app.core.ports.queries.member_queries import MemberQueries


class MemberListResult(BaseModel):
    """회원 목록 한 페이지가 응용을 떠나는 모양."""

    # 응답 본문 그 자체다 — 라우터가 이 타입을 `response_model` 로 선언하고 통과시킨다.
    model_config = ConfigDict(frozen=True)

    items: list[MemberDetailResult]  # 잘라낸 한 페이지. 조건에 맞는 게 없으면 빈 리스트
    total: int  # **필터 적용 후** 전체 건수. `len(items)` 와 다르다(페이지가 잘렸으므로)


class ListMembersUsecase:
    """검색어·상태·매장 조건으로 회원 목록을 좁혀 한 페이지를 완성한다."""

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
            query: 검색어. 이메일·이름·전화번호를 부분일치로 훑는다. 전화번호로 읽히면
                값객체 표기로 접은 항을 함께 건다 — 사용자는 `010-5555-1996` 처럼 치는데
                저장은 숫자만이라, 접지 않으면 자기 눈에 보이는 번호로 못 찾는다.
            status: `"active"` · `"suspended"`. 없으면 안 거른다.
            store_id: 그 매장에 **활성 소속**이 있는 회원만.
            limit: 한 페이지 크기.
        Returns:
            잘라낸 페이지와 필터 적용 후 전체 건수.
        """
        # 1 조건을 조회 포트로 넘긴다. 필터·정렬·페이지네이션은 그쪽 SQL 이 진다.
        view = self.member_queries.list_members(
            query=query,
            phone_query=_as_phone(query),
            status=status,
            store_id=store_id,
            limit=limit,
        )

        # 2 돌아온 View 를 Result 로 옮긴다 — 화면에 무엇을 실을지는 응용이 정한다.
        return MemberListResult(
            items=[MemberDetailResult.of(item.member, item.memberships) for item in view.items],
            total=view.total,
        )


def _as_phone(query: str | None) -> str | None:
    """검색어가 전화번호로 읽히면 값객체 표기로 접어 돌려준다. 아니면 `None`.

    **정규화의 소유자는 `Phone` 값객체 하나다.** 여기서 규칙을 다시 적거나 SQL 로 컬럼을
    접으면 같은 규칙이 두 벌이 되고, 그 둘이 갈리는 날 화면과 검색이 어긋난다 — 저장된
    번호가 두 표기로 갈려 있으면 목록 검색이 그걸 못 찾는다.

    이름·이메일 검색어는 값객체가 거절하므로 `None` 이 되어 이 항이 안 걸린다.
    """
    if not query:
        return None
    try:
        return Phone.model_validate(query).value
    except ValidationError:
        return None
