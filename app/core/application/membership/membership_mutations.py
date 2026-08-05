"""application · Helper — 요청(PATCH 본문)을 소속 엔티티의 행위로 옮기는 자리.

회원 쪽 짝은 2026-08-04 에 엔티티(`Member.change`)로 접었다. 정본 U 슬롯이 `mutate: Callable[[Membership], None]` 을
받게 되면서 "요청의 `status` 키가 엔티티의 어느 전이인가"를 아는 자리가 필요해졌고, 그 앎은
**채널(HTTP PATCH 본문)에 붙은 지식**이라 저장소가 아니라 응용 층 몫이다.

**전이 순서가 계약이다.** 결합 PATCH(role+status)를 한 트랜잭션으로 남기는 것이 U 를 여는
이유인데, 엔티티 메서드 둘을 아무 순서로나 부르면 그 자체가 거절 사유를 만든다:
  · `change_role` 은 **보관된 소속을 거부한다** → 재활성이 먼저여야 한다.
  · 그런데 보관으로 가는 결합 요청(`{store_role, status: archived}`)은 반대다 —
    보관을 먼저 하면 그 다음 역할 변경이 거부된다.
그래서 **활성인 동안 역할을 옮긴다**: 되살리기 → 역할 → 보관. 구 `update_membership` 은
두 컬럼을 한 `.values()` 로 동시에 찍어 순서가 없었고, 이 배치가 그 결과를 그대로 낸다.

NOTE **보관된 채로 머무는 역할 변경도 같은 규율을 탄다.** `{store_role}` 만 보낸(또는
`{store_role, status: archived}` 를 보낸) 보관된 소속은 최종 상태가 보관이지만, 그래도
역할은 바뀌어야 한다 — 구현이 화이트리스트 UPDATE 라 `('staff','archived')` 에
`{'store_role':'manager'}` 를 보내면 `('manager','archived')` 로 200 이었다(2026-08-01
라이브 Postgres 차분 스윕으로 네 조합 실측). 그래서 ①의 되살리기 조건은 "요청이 활성화인가"
가 아니라 "②가 살아 있는 동안 돌아야 하는가"다. 이때의 되살리기는 **임시**이고 ③이
원래대로 되돌린다 — 트랜잭션 밖에서는 보이지 않는다(U 가 mutate 전/후 스냅샷만 보고
불변식을 세고, 저장은 통짜 UPDATE 한 번이다).

NOTE **멱등 재전이는 엔티티에 닿기 전에 걸러진다** — 구 계약을 그대로 둔다.
구현은 화이트리스트 UPDATE 라 이미 그 역할·상태인 소속에 같은 값을 보내도 200 이었다.
엔티티는 그것을 `MEMBERSHIP_CONFLICT` 로 거부한다(`change_role`·`archive`·
`reactivate` 셋 다). 그 엄격함을 여기서 켜면 **리팩터가 응답 계약을 조용히 바꾼다** —
Aircon 파일럿의 판정 ⓐ("없애는 게 아니라 미룬다")와 같은 자리다. 그래서 값이 실제로
달라질 때만 전이 메서드를 부르고, 아무것도 안 달라지면 mutate 는 no-op 이다.
남은 창: no-op 이어도 U 의 통짜 UPDATE 는 발행되므로 `updated_at` 은 올라간다 — 이것도
구 동작 그대로다(구현이 `updated_at=func.now()` 를 무조건 얹었다).
"""

from datetime import datetime
from typing import Callable

from app.core.domain.models.member.enums.membership_status import MembershipStatus
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.membership import Membership


def membership_mutation(fields: dict, *, now: datetime) -> Callable[[Membership], None]:
    """PATCH 본문 → 엔티티 콜백.

    Args:
        fields: `model_dump(exclude_unset=True)` 로 만든 dict. 값이 `None` 인 키는 DTO
            (`UpdateDashboardMembershipRequest.validate_partial`)가 이미 422 로 막는다 —
            소속에는 "비울 수 있는 필드"가 없어 회원의 `phone` 같은
            explicit-null 갈래가 없다.
        now: 전이 시각. 벽시계를 여기서 읽지 않는다(clock 규약 §3).
    Returns:
        저장소 U 슬롯에 넘길 콜백. 빈 본문 거부는 여기가 아니라 호출자(usecase)가 진다 —
        **대상 행을 잠그기 전**에 400 이 나가야 구 순서가 보존된다.
    """
    requested_role = fields.get("store_role")
    requested_status = fields.get("status")

    def mutate(membership: Membership) -> None:
        wants_active = (
            requested_status is not None and MembershipStatus(requested_status) is MembershipStatus.ACTIVE
        )
        wants_archived = (
            requested_status is not None and MembershipStatus(requested_status) is MembershipStatus.ARCHIVED
        )
        # 요청 전 상태를 붙잡아 둔다 — ①이 임시로 되살리면 ③에서 `is_active()` 로는
        # "원래 보관이었나"를 더 이상 못 읽는다.
        was_archived = not membership.is_active()
        role = StoreRole(requested_role) if requested_role is not None else None
        # 멱등 재전이는 엔티티에 닿기 전에 걸린다(모듈 docstring NOTE).
        role_changes = role is not None and not membership.has_role(role)

        # ① 되살리기가 먼저 — `change_role` 은 보관된 소속을 거부한다. 요청이 활성화일
        #    때뿐 아니라 **보관된 채 역할만 옮기는 요청**에서도 돌아야 한다. 후자는
        #    임시 되살리기이고 ③이 되돌린다.
        if was_archived and (wants_active or role_changes):
            membership.reactivate(now=now)

        # ② 역할은 살아 있는 동안 옮긴다.
        if role_changes:
            assert role is not None  # role_changes 가 role 부재를 이미 배제한다(타입 좁히기).
            membership.change_role(role, now=now)

        # ③ 보관은 마지막 — 여기서 비활성이 되면 위 ②가 이미 끝나 있다. 요청이 보관이거나,
        #    ①이 임시로 되살린 것(원래 보관 + 활성화 요청 아님)을 되돌리는 두 갈래다.
        #    "매장에 활성 owner 가 남는가"는 이 콜백이 아니라 U 의 저장 시점 불변식이 센다
        #    (다른 소속 전체를 봐야 아는 규칙이라 한 인스턴스로는 판정할 수 없다).
        #    불변식은 mutate **전/후** 스냅샷만 보므로 임시 되살리기는 그쪽에 안 보인다 —
        #    보관→보관 요청이 재활성 게이트(`ensure_member_and_store_connectable`)를
        #    건드리지 않는 구 동작이 그대로 남는다.
        if membership.is_active() and (wants_archived or (was_archived and not wants_active)):
            membership.archive(now=now)

    return mutate
