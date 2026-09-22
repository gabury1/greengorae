"""MembershipQueries 포트 — 소속(membership) 투영의 조회 계약."""

from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.ports.contracts.membership import MembershipView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class MembershipQueries(Protocol):
    """소속 투영 계약."""

    def list_memberships(self, member_id: UUID) -> list[MembershipView]:
        """그 회원의 소속 목록(매장 이름·상태를 조인한 투영).

        정렬(`status asc, created_at desc, id desc`)이 얹혀 있다.

        Returns:
            소속이 없으면 빈 리스트. **회원이 없어도 빈 리스트다** — 존재 판정은 여기서
            하지 않는다(정본 `MemberRepository.find` 가 진다).
        """
        ...

    def find_membership(self, membership_id: UUID) -> MembershipView | None:
        """소속 한 건의 같은 투영. 쓰기(정본 `create`·`update`)의 결과를 화면 모양으로 옮긴다.

        Returns:
            없으면 None.
        """
        ...
