"""application · Helper — 소속을 **부여**하는 두 조립. 신규·멱등·재활성·승격의 갈래가 여기 있다.

`membership_mutations.py`(PATCH 본문 → 엔티티 행위) · `read_membership.py`(쓰기 결과
→ 화면 계약)와 같은 자리다: 유스케이스 하나가 소유하기엔 둘 이상이 쓰고, 저장소가 소유하면
도메인 지식이 어댑터로 내려간다.

**왜 생겼나.** 2026-08-02 전까지 이 조립은 저장소 원자 둘(`MembershipRepository.grant` ·
`transfer_owner`) **안**에 있었다. 그래서 `Membership.grant` 팩토리를 어댑터가 직접 불렀고
("새 소속은 무슨 상태로 태어나는가"를 저장소가 알고 있었다), 재활성·승격의 전이 순서도
어댑터 코드였다. 묶여 있던 이유는 원자성이 아니라 **트랜잭션 경계가 어댑터에만 있어서**다 —
`UnitOfWork` 가 그 경계를 여기로 올린다.

**한 덩어리는 바깥 하나만 연다.** 두 함수가 각각 `with unit_of_work:` 를 열고, 그 안에서
부르는 저장소 슬롯은 자기 트랜잭션을 새로 열지 않고 합류한다(`write_tx` · `find_by` 의
`current_session`). 중첩은 거절되므로(RuntimeError) 호출자는 이 함수 밖에서 UoW 를 열지
않는다 — 유스케이스 넷 중 이 둘만 UoW 를 받는 이유가 그것이다.

NOTE **화면 투영은 이 블록 밖에서 읽는다.** `read_membership` 은 조회 포트를 타고 그쪽은
자기 세션을 연다 — 커밋 전에 부르면 방금 쓴 행이 안 보인다. 그 순서는 유스케이스가 진다.

## 두 조립이 갈리는 자리는 "이미 활성일 때" 하나뿐이다

  · `grant` — **멱등이거나 거절이다.** 같은 역할이면 그대로 돌려주고(쓰기 없음), 다른
    역할이면 `ACTIVE_MEMBERSHIP_ROLE_CONFLICT`. 역할 변경은 이 경로가 아니라
    PATCH(`UpdateMembershipUsecase`)다.
  · `promote_to_owner` — **승격이다.** 지금 무슨 역할이든 owner 로 올린다. 이미
    owner·active 여도 U 슬롯을 그대로 태운다: 구 `transfer_store_owner` 가 조건 없이
    UPDATE 를 발행해 `updated_at` 을 올렸고, 그 계약을 바꾸지 않는다(U 는 mutate 가
    no-op 이어도 통짜 UPDATE 를 발행한다 — 포트 `update` 의 docstring 이 그 자리다).
  기존 owner 를 **강등하지 않는다.** 스키마가 매장당 다중 owner 를 허용하고 응답의
  `previous_owner` 는 오늘 항상 `null` 이다 — 강등하는 쪽을 원하면 그건 계약 변경이지
  리팩터가 아니다.

## 선행 게이트가 어디로 갔나 (구 동작과 갈리는 유일한 자리)

구 원자 둘은 **무조건 맨 앞에서** `ensure_member_and_store_connectable`(회원 active·미탈퇴,
매장 존재·운영 상태)을 걸었다. 지금은 **쓰는 갈래만** 건다:
  · 신규 삽입 → `create` 의 저장 시점 불변식이 건다.
  · 재활성(보관 → 활성) → `update` 의 저장 시점 불변식 ②가 건다.
  · **멱등 반환(쓰기 없음) → 안 건다.** 여기가 갈리는 자리다 — 정지된 회원에게 이미 있는
    활성 소속을 같은 역할로 다시 부여하면 구 동작은 404 였고 지금은 200 이다.
  · **이미 owner·active 인 승격(쓰기 있음, 전이 없음) → 안 건다.** `update` 의 ②는
    "비활성 → 활성" 에만 걸리므로, 비운영 매장에서도 `updated_at` 만 오르고 200 이다
    (구 동작은 409).
바꾼 이유는 **게이트가 저장 시점 불변식이기 때문**이다 — 쓰지 않는 호출에 저장 불변식을
걸면 그 규칙이 조회 권한 검사로 변질된다. 그리고 그 조회를 조립 층으로 끌어올리려면
매장을 엔티티로 재구성해야 하는데, 그건 `StoreQueries.exists` docstring 이 이름으로 거절한
방향이다(재구성 실패라는 새 실패 모드를 물려받는다). 두 갈래 다
`tests/integration/test_dashboard_member_api_db.py` 가 고정한다.
"""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.membership import Membership
from app.core.domain.services.membership import membership_rules_service
from app.core.ports.repositories.membership_repository import MembershipRepository
from app.core.ports.unit_of_work import UnitOfWork


def _reach(role: StoreRole, *, now: datetime) -> Callable[[Membership], None]:
    """소속을 `살아 있고 이 역할` 상태로 데려가는 U 콜백. 없는 전이는 안 부른다.

    **순서가 계약이다** — `change_role` 은 보관된 소속을 거부하므로 되살리기가 먼저다.
    구 어댑터의 재활성 갈래가 같은 순서였고(그쪽 주석이 그 이유를 적고 있었다), 그 앎이
    여기로 올라왔다. 이미 그 상태면 아무것도 안 부른다 — 엔티티는 멱등 재전이를
    `MEMBERSHIP_CONFLICT` 로 거부하므로, 부르면 구 계약이 조용히 바뀐다
    (`membership_mutations` 의 NOTE 와 같은 판단).
    """

    def mutate(membership: Membership) -> None:
        if not membership.is_active():
            membership.reactivate(now=now)
        if not membership.has_role(role):
            membership.change_role(role, now=now)

    return mutate


def grant(
    unit_of_work: UnitOfWork,
    membership_repository: MembershipRepository,
    *,
    member_id: UUID,
    store_id: UUID,
    role: StoreRole,
    now: datetime,
) -> Membership:
    """소속을 부여한다 — 없으면 만들고, 보관돼 있으면 되살리고, 활성이면 멱등이다.

    트랜잭션을 **여기서 연다.** 이미 열린 덩어리 안이면 `grant_in_transaction` 을 써라 —
    중첩은 `UnitOfWork` 가 `RuntimeError` 로 거절한다.

    Raises:
        AppException: 이미 활성인데 요청 역할이 다르면
            MembershipErrorCode.ACTIVE_MEMBERSHIP_ROLE_CONFLICT. 그 밖의 실패
            (회원·매장 게이트, 유니크 충돌)는 `create`/`update` 슬롯이 던진다.
    """
    with unit_of_work:
        return grant_in_transaction(
            membership_repository,
            member_id=member_id,
            store_id=store_id,
            role=role,
            now=now,
        )


def grant_in_transaction(
    membership_repository: MembershipRepository,
    *,
    member_id: UUID,
    store_id: UUID,
    role: StoreRole,
    now: datetime,
) -> Membership:
    """`grant` 의 알맹이 — **이미 열린 트랜잭션 안에서** 부른다.

    부여가 다른 쓰기와 한 덩어리여야 하는 자리가 있다. 초대 소비
    (`application/membership/redeem_store_invitation_usecase.py`)가 그렇다 — 초대 한 장을 소진
    표시하는 UPDATE 와 이 부여가 갈리면, 소진만 커밋되고 소속이 안 생기는 창이 열린다.
    그쪽은 자기 `with unit_of_work:` 를 이미 쥐고 있으므로 `grant` 를 부르면 중첩 거절에
    걸린다.

    NOTE **경계를 안 연다.** 이 함수를 트랜잭션 밖에서 부르면 세 슬롯이 각자 커밋한다 —
    `find_by` 와 `update` 사이가 남에게 열리고, 위 "소진만 커밋" 과 같은 모양이 된다.
    부르는 쪽이 `UnitOfWork` 를 쥐고 있는지 확인해라.

    갈래·예외는 `grant` 와 같다.
    """
    existing = membership_repository.find_by(member_id=member_id, store_id=store_id)
    if existing is None:
        return membership_repository.create(
            Membership.grant(member_id=member_id, store_id=store_id, role=role, now=now)
        )
    if existing.is_active():
        # 조회(위 find_by)와 판정(아래 도메인 서비스)을 가른다. 멱등이면 쓰지 않는다.
        membership_rules_service.ensure_active_membership_role_matches(
            current_role=existing.store_role.value,
            requested_role=role.value,
        )
        return existing
    return membership_repository.update(
        member_id=member_id, membership_id=existing.id, mutate=_reach(role, now=now)
    )


def promote_to_owner(
    unit_of_work: UnitOfWork,
    membership_repository: MembershipRepository,
    *,
    member_id: UUID,
    store_id: UUID,
    now: datetime,
) -> Membership:
    """그 매장의 owner 자리를 이 회원에게 준다 — 없으면 만들고, 있으면 승격한다.

    `from_member_id` 인자가 없다. 기존 owner 를 강등하지 않기 때문이다(모듈 docstring) —
    점유자 0인 파라미터를 미리 두면 다음 사람이 그것을 채우려다 계약을 조용히 바꾼다.
    """
    with unit_of_work:
        existing = membership_repository.find_by(member_id=member_id, store_id=store_id)
        if existing is None:
            return membership_repository.create(
                Membership.grant(
                    member_id=member_id,
                    store_id=store_id,
                    role=StoreRole.OWNER,
                    now=now,
                )
            )
        # 이미 owner·active 여도 U 를 태운다 — 구 `transfer_store_owner` 의 무조건 UPDATE.
        return membership_repository.update(
            member_id=member_id,
            membership_id=existing.id,
            mutate=_reach(StoreRole.OWNER, now=now),
        )
