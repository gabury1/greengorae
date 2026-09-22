"""domain · Service — 소속을 **부여**할 때 무엇이 옳은가. 신규·멱등·재활성·승격의 갈래."""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.membership import Membership
from app.core.ports.repositories.membership_repository import MembershipRepository


def _reach(role: StoreRole, *, now: datetime) -> Callable[[Membership], None]:
    """소속을 `살아 있고 이 역할` 상태로 데려가는 U 콜백. 없는 전이는 안 부른다.

    **순서가 계약이다** — `change_role` 은 보관된 소속을 거부하므로 되살리기가 먼저다.
    이미 그 상태면 아무것도 안 부른다 — 엔티티가 멱등 재전이를 `MEMBERSHIP_CONFLICT` 로
    거부하므로, 부르면 계약이 조용히 바뀐다.
    """

    def mutate(membership: Membership) -> None:
        if not membership.is_active():
            membership.reactivate(now=now)
        if not membership.has_role(role):
            membership.change_role(role, now=now)

    return mutate


class MembershipGrantService:
    def __init__(self, membership_repository: MembershipRepository):
        self.membership_repository = membership_repository

    def grant(
        self,
        *,
        member_id: UUID,
        store_id: UUID,
        role: StoreRole,
        now: datetime,
    ) -> Membership:
        """소속을 부여한다 — 없으면 만들고, 보관돼 있으면 되살리고, 활성이면 멱등이다.

        Args:
            member_id: 붙일 회원.
            store_id: 붙일 매장.
            role: 부여할 역할. 이미 활성이고 같으면 **쓰지 않고** 그대로 돌려준다.
            now: 팩토리·전이가 같은 값을 쓰도록 한 번 읽어 넘긴 시각.
        Returns:
            저장된(또는 멱등이면 이미 있던) 소속 엔티티.
        Raises:
            AppException: 회원·매장 게이트와 유니크 충돌은 `create`/`update` 슬롯이 던진다.
                이 메서드가 직접 던지는 것은 없다.
        """
        # 갈래를 고르는 조회다 — **잠그지 않는다**(`for_update` 기본값 `False`). 아래 멱등
        # 갈래는 쓰기가 0이라, 켜면 안 고칠 행을 커밋까지 쥔다(포트 docstring 셋째 축).
        existing = self.membership_repository.find_by(member_id=member_id, store_id=store_id)
        if existing is None:
            return self.membership_repository.create(
                Membership.grant(member_id=member_id, store_id=store_id, role=role, now=now)
            )
        # 같은 역할이면 **쓰지 않는다** — 한 번 더 부르나 한 번 부르나 결과가 같다.
        if existing.is_active() and existing.has_role(role):
            return existing
        # TODO(은수): **매장의 owner 규칙을 정해야 한다** — 백로그 Q.
        #   활성·다른 역할이면 이 슬롯이 역할을 덮어쓴다. 막지 않는 이유는 부여와 PATCH 두
        #   창구가 같은 권한(`get_dashboard_admin_session`)이라, 여기서 409 로 막아도
        #   지키는 것이 없기 때문이다.
        #   NOTE 그 결과 **부여로도 owner 를 만들 수 있다.** 지금은 그것을 막을 근거가 어디에도
        #   없어서(DB 제약 0개, 코드는 오히려 "최소 1"과 다중 owner 를 지킨다) 막지 않는다.
        #   owner 를 몇으로 할지가 정해지면 이 자리가 그 규칙을 받는다.
        return self.membership_repository.update(
            member_id=member_id, membership_id=existing.id, mutate=_reach(role, now=now)
        )

    def promote_to_owner(
        self,
        *,
        member_id: UUID,
        store_id: UUID,
        now: datetime,
    ) -> Membership:
        """그 매장의 owner 자리를 이 회원에게 준다 — 없으면 만들고, 있으면 승격한다.

        `from_member_id` 인자가 없다. 기존 owner 를 강등하지 않기 때문이다 — 점유자 0인
        파라미터를 미리 두면 다음 사람이 그것을 채우려다 계약을 조용히 바꾼다.
        """
        # 갈래를 고르는 조회다 — **잠그지 않는다**. 아래 U 가 자기 락 술어로 행을 다시 읽어
        # mutate 를 먹이므로 이 읽기가 낡아도 결과가 안 갈리고, C 갈래는 잠글 행이 없다.
        existing = self.membership_repository.find_by(member_id=member_id, store_id=store_id)
        if existing is None:
            return self.membership_repository.create(
                Membership.grant(
                    member_id=member_id,
                    store_id=store_id,
                    role=StoreRole.OWNER,
                    now=now,
                )
            )
        # 이미 owner·active 여도 U 를 태운다 — `updated_at` 을 올리는 무조건 UPDATE 다.
        return self.membership_repository.update(
            member_id=member_id,
            membership_id=existing.id,
            mutate=_reach(StoreRole.OWNER, now=now),
        )
