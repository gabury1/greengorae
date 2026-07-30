"""AdminQueries 포트 — 대시보드 회원(member) 도메인의 조회(투영) 계약.

목적: 엔티티 하나로 답할 수 없는 것(여러 엔티티를 조인한 투영·집계·화면 전용 조립)을
      정본 포트(AdminMemberRepository)에서 떼어내, 조회 전용 계약으로 따로 세운다.
      정본이 엔티티를 주고받는 자리이므로, 저장소가 View 조립소가 되지 않도록 자리를 가른다.
주요 협력자:
  · 구현체 PostgresAdminQueries (outbound 어댑터) — 정본 저장소
    (PostgresAdminMemberRepository)와 파일 단위로 갈라져 있다(독립성 계약이 파일 단위라,
    한 파일에 두 갈래가 있으면 교차를 구조적으로 검출할 수 없다).
  · ListMembersUsecase (대시보드 회원 목록).
  · app.core.ports.contracts.member (회원/멤버십 read model).

여기 오는 기준은 반환 타입이 아니라 **메서드의 성격**이다 — 단일 엔티티(목록 포함)로
답할 수 있으면 정본(`ports/repositories/admin_repository.py`)에 남는다. `list_members`는
회원 행 자체만으로 답이 되지 않는다 — 매장(store)까지 조인한 소속 목록을 회원마다 실어
보내고, 필터 적용 후 전체 건수(total)를 함께 집계한다. 조인 + 집계 + 페이지네이션 투영이라
조회다.
"""

from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.ports.contracts.member import (
    DashboardMemberStatus,
    DashboardMemberList,
)


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class AdminQueries(Protocol):
    """대시보드 회원 조회(목록 투영) 계약."""

    def list_members(
        self,
        *,
        query: str | None = None,
        status: DashboardMemberStatus | None = None,
        store_id: UUID | None = None,
        limit: int = 50,
    ) -> DashboardMemberList: ...
