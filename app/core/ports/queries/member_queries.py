"""MemberQueries 포트 — 회원 목록 투영의 조회 계약."""

from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.member.member import MemberStatus
from app.core.ports.contracts.member import MemberListView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class MemberQueries(Protocol):
    """회원 목록 투영 계약."""

    def list_members(
        self,
        *,
        query: str | None = None,
        phone_query: str | None = None,
        status: MemberStatus | None = None,
        store_id: UUID | None = None,
        limit: int = 50,
    ) -> MemberListView:
        """검색어·상태·매장으로 좁힌 한 페이지와 필터 적용 후 전체 건수.

        Args:
            query: 이메일·이름·전화번호를 훑는 부분일치 검색어.
            phone_query: 같은 검색어를 전화번호 표기로 접은 것(응용이 값객체로 접어 넘긴다).
                전화번호로 안 읽히면 `None` 이고, 그러면 이 항을 걸지 않는다.
        Returns:
            `items`(잘라낸 페이지)와 `total`(전체 건수)을 분리해 담은 목록 View.
            **화면 모양이 아니다** — 그 조립은 응용이 진다(`MemberDetailResult.of`).
        """
        ...
