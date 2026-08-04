"""MemberQueries 포트 — 회원 목록 투영의 조회 계약.

목적: 엔티티 하나로 답할 수 없는 것(여러 엔티티를 조인한 투영·집계·화면 전용 조립)을
      정본 포트(`MemberRepository`)에서 떼어내 조회 전용 계약으로 세운다. 정본이 엔티티를
      주고받는 자리이므로, 저장소가 View 조립소가 되지 않도록 자리를 가른다.
경계: **회원만 다룬다.** 소속 투영은 `MembershipQueries` 소관이다 — 전에는 둘이
      `AdminQueries` 한 지붕에 있었다(아래).
주요 협력자:
  · 구현체 `PostgresMemberQueries` (outbound 어댑터) — 정본 저장소
    (`PostgresMemberRepository`)와 파일 단위로 갈라져 있다(독립성 계약이 파일 단위라,
    한 파일에 두 갈래가 있으면 교차를 구조적으로 검출할 수 없다).
  · `ListMembersUsecase`.
  · `app.core.ports.contracts.member` (회원 read model).

여기 오는 기준은 반환 타입이 아니라 **메서드의 성격**이다 — 단일 엔티티(목록 포함)로
답할 수 있으면 정본(`ports/repositories/member_repository.py`)에 남는다. `list_members` 는
회원 행 자체만으로 답이 되지 않는다: 매장까지 조인한 소속 목록을 회원마다 실어 보내고,
필터 적용 후 전체 건수(total)를 함께 집계한다. 조인 + 집계 + 페이지네이션 투영이라 조회다.

NOTICE 이 포트는 2026-08-04 에 `AdminQueries` 를 가르며 생겼다. 그 이름은 **채널 이름**
(대시보드 관리자)이었고, 그래서 성격이 다른 조회 셋 — 회원 목록 하나와 소속 투영 둘 —
이 "같은 화면이 쓴다"는 이유만으로 한 지붕에 있었다. 정본 포트에서는 그 이름을 이미 걷었는데
(`AdminMemberRepository` → `MemberRepository`) 조회 쪽만 남아 있었다. 같은 폴더의 다른 포트
일곱(`device_queries`·`store_queries`·`feedback_queries` …)은 전부 **무엇을 조회하는지**로
이름이 붙는다.
"""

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
