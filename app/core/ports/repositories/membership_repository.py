"""Membership 정본 포트 — 회원↔매장 소속 한 행의 부여·전이.

`AdminMembershipRepository`(대시보드 채널 이름)에서 갈라져 나왔다. 같은 `memberships`
테이블을 초대 소비 경로(`StoreInvitationRepository.redeem`)도 쓰는데, 채널로 포트를 가르면
같은 엔티티에 포트가 둘이 된다.

**열린 슬롯은 U 하나와 원자 둘이다. 나머지는 비운다:**
  · C   — 소속이 생기는 길은 `grant`(부여, 재활성 포함)와 `redeem`(초대 소비) 둘 다 원자다.
          둘 다 선행 게이트(회원·매장 연결 가능)를 같은 트랜잭션에서 걸어야 한다.
  · R   — 단건 되찾기의 점유자가 0이다. 화면이 쓰는 것은 매장을 조인한 투영
          (`store_name`·`store_status`)이라 `Membership` 엔티티로는 답이 안 된다 →
          조회 포트(`AdminQueries.find_membership`·`.list_memberships`).
  · find_by — `uq_memberships_member_id_store_id` 는 진짜 자연키지만, 그 키로 읽는 자리는
          전부 뒤에 쓰기가 붙어(`grant`·`transfer_owner`) 원자 안의 `FOR UPDATE` 로 산다.
          슬롯으로 빼면 읽기와 쓰기 사이가 창이 된다.
  · find_all·D — 목록은 조회 포트. 소속은 지우지 않는다(보관이 전이다).
"""

from datetime import datetime
from typing import Callable, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.membership import Membership


@runtime_checkable
class MembershipRepository(Protocol):
    # ------------------------------------------------------------------ #
    # 원자                                                                 #
    # ------------------------------------------------------------------ #

    def grant(
        self,
        *,
        member_id: UUID,
        store_id: UUID,
        role: StoreRole,
        now: datetime,
    ) -> Membership:
        """소속을 부여한다 — 보관된 행이 있으면 **되살리고**, 없으면 새로 만든다.

        **재활성 분기를 자기 안에 유지한다.** 별도 `reactivate` 원자를 두면 선행 게이트
        (회원 active·미탈퇴, 매장 연결 가능)가 두 벌로 갈리고, "있으면 재활성 없으면 생성"의
        판정과 실행 사이가 창이 된다. 그래서 `(member_id, store_id)` 행을 `FOR UPDATE` 로
        잡은 뒤 같은 트랜잭션에서 갈린다.

        이미 **활성**인 소속이면 멱등이다 — 같은 역할이면 그대로 돌려주고, 다른 역할이면
        거부한다(역할 변경은 이 경로가 아니라 `update` 다).

        Raises:
            AppException: 회원이 active·미탈퇴가 아니면
                MemberErrorCode.DASHBOARD_USER_NOT_FOUND. 매장이 없으면
                StoreErrorCode.STORE_NOT_FOUND. 매장이 연결 가능한 운영 상태
                (ACTIVE/ONBOARDING)가 아니거나 DB 제약 충돌이면
                MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT. 이 매장에 이미 활성 소속이
                있는데 요청 역할이 그것과 다르면
                MemberErrorCode.DASHBOARD_ACTIVE_MEMBERSHIP_ROLE_CONFLICT.
        """
        ...

    def transfer_owner(
        self,
        *,
        store_id: UUID,
        member_id: UUID,
        now: datetime,
    ) -> Membership:
        """그 매장의 owner 자리를 이 회원에게 준다 — 소속이 없으면 만들고, 있으면 승격한다.

        **`from_member_id` 인자를 두지 않는다.** 이 연산은 기존 owner 를 강등하지 않는다
        (스키마가 매장당 다중 owner 를 허용하고, 응답 계약의 `previous_owner` 도 항상
        `null` 이다 — `ports/contracts/member.DashboardOwnerTransfer` 주석). 강등하는 쪽을
        원하면 그건 계약 변경이지 리팩터가 아니다. 점유자 0인 파라미터를 미리 두면 다음
        사람이 그것을 채우려다 계약을 조용히 바꾼다.

        Raises:
            AppException: 새 owner 가 될 회원이 active·미탈퇴가 아니면
                MemberErrorCode.DASHBOARD_USER_NOT_FOUND. 매장이 없으면
                StoreErrorCode.STORE_NOT_FOUND. 매장이 연결 가능한 운영 상태가 아니면
                MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT. DB 제약 충돌이면
                MemberErrorCode.DASHBOARD_OWNER_TRANSFER_CONFLICT.
        """
        ...

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(
        self,
        membership_id: UUID,
        mutate: Callable[[Membership], None],
        *,
        member_id: UUID,
    ) -> Membership:
        """대상 행을 잠그고, 엔티티로 복원해 `mutate` 를 먹인 뒤, 통짜로 되쓴다.

        구 `update_membership(fields)` · `change_role` · `archive` · `reactivate` 네 자리가
        하나로 모인다. **결합 PATCH(role+status)가 한 트랜잭션으로 남는 것**이 이 슬롯을
        여는 이유다 — 둘을 갈라 두면 역할만 바뀌고 상태는 안 바뀐 중간 상태가 커밋된다.

        `member_id` 는 경계다. **락 술어에 함께 건다** — 잠그고 나서 파이썬으로 비교하면
        그 사이가 TOCTOU 창이고, 남의 소속을 오조작하는 요청이 프로세스 안까지 들어온다.
        (매장 경계가 아니라 소유 회원 경계다. `memberships` 는 회원에 매달린 행이다.)

        **저장 시점 불변식 둘**을 mutate 전/후 스냅샷 비교로 같은 트랜잭션에서 건다:
          ① 활성 owner 에서 벗어나면(강등 또는 보관) — 그 매장에 활성 owner 가 남는지 센다.
          ② 비활성 → 활성으로 되살리면 — 회원·매장이 지금도 연결 가능한지 본다.

        Raises:
            AppException: 대상 소속을(`membership_id` + `member_id` 로 특정) 못 찾으면
                MemberErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND. 이 변경이 매장에 활성
                owner 를 하나도 안 남기면 MemberErrorCode.DASHBOARD_LAST_OWNER_FORBIDDEN.
                재활성 시 회원이 active·미탈퇴가 아니면
                MemberErrorCode.DASHBOARD_USER_NOT_FOUND, 매장이 없으면
                StoreErrorCode.STORE_NOT_FOUND, 매장이 비운영이거나 DB 제약 충돌이면
                MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT.
        Returns:
            갱신된 행으로 재구성한 소속. `| None` 은 없다.
        """
        ...
