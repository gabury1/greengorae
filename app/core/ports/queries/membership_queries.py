"""MembershipQueries 포트 — 소속(membership) 투영의 조회 계약.

목적: 매장을 조인한 소속 투영을 정본 포트(`MembershipRepository`)에서 떼어내 조회 전용
      계약으로 세운다.
경계: **소속만 다룬다.** 회원 목록은 `MemberQueries` 소관이다.
주요 협력자:
  · 구현체 `PostgresMembershipQueries` (outbound 어댑터) — 정본 저장소
    (`PostgresMembershipRepository`)와 파일 단위로 갈라져 있다.
  · `ListMembershipsUsecase`(목록) · 회원 셋(`GetMember`·`UpdateMember`·`SuspendMember`)의
    응답 조립 · 소속 넷(부여·수정·보관·소유이관)의 쓰기 뒤 재조회(`read_membership`).
  · `app.core.ports.contracts.member` (소속 read model).

여기 오는 기준은 반환 타입이 아니라 **성격**이다 — `Membership` 엔티티에 `store_name`·
`store_status` 두 필드가 **없다**(엔티티는 자기 한 행으로 답하는 것만 진다). 엔티티 하나로
답할 수 없으면 조회다.

NOTICE 이 포트는 2026-08-04 에 `AdminQueries` 를 가르며 생겼다 — 자세한 이유는
`member_queries.py` 의 같은 절에 적었다.
"""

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

            전에는 회원 부재를 `None` 으로 갈라 돌려줬다. 그 구분을 실제로 쓰는 소비자는
            넷 중 하나뿐이었고(소속 목록 조회), 나머지 셋은 이미 회원을 손에 든 채 불러
            `or []` 로 그 답을 **버렸다** — 답을 안 쓰는 `select 1 from members` 가 매 요청
            SQL 한 문장이었다(2026-08-04).
        """
        ...

    def find_membership(self, membership_id: UUID) -> MembershipView | None:
        """소속 한 건의 같은 투영. 쓰기(정본 `create`·`update`)의 결과를 화면 모양으로 옮긴다.

        Returns:
            없으면 None.
        """
        ...
