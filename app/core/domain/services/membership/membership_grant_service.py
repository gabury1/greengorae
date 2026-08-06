"""domain · Service — 소속을 **부여**할 때 무엇이 옳은가. 신규·멱등·재활성·승격의 갈래.

부여 한 번이 이미 있는 소속을 어떻게 다루는지를 이 서비스가 정한다. 유니크 제약
(`uq_memberships_member_id_store_id`)은 *"한 (회원, 매장)에 소속이 둘일 수 없다"* 까지만
말하고 그 제약을 만족시키는 길 중 어느 쪽을 고르는지가 업무 규칙이라, 소속 한 행에
담기지 않는다.

- `grant` — 없으면 만들고, 보관돼 있으면 되살리고, 활성·같은 역할이면 쓰지 않고 그대로
  돌려주고, 활성·다른 역할이면 그 역할로 옮긴다
- `promote_to_owner` — 지금 무슨 역할이든 owner 로 올린다. 이미 owner·active 여도 U 슬롯을
  그대로 태워 `updated_at` 을 올린다. 기존 owner 를 **강등하지 않는다**
- 부작용은 `MembershipRepository` 의 `create`/`update` 를 통한 저장뿐이다
- 경계를 열지 않는다 — 남이 연 경계 안에서도, 밖에서도 돈다. **이 조립이 경계를 요구하지도
  않는다**(2026-08-06 에 고친 문장이다): 두 메서드 다 몸이 `find_by` → `create` **또는**
  `update` 라 쓰기가 하나이고, 갈릴 것이 없으면 원자성도 없다(`UnitOfWork` 판별식).
  전에 여기 적혀 있던 *"밖에서 부르면 그 사이가 남에게 열린다"* 는 블록이 못 지키는 것을
  지킨다고 말하고 있었다 — 기본 격리수준(`READ COMMITTED`)에서 `find_by` 와 뒤따르는 쓰기는
  감싸도 한 스냅샷이 아니다. 창을 닫는 것은 락이고, 그 락은 `update` 슬롯 **안**에 있다
  (`with_for_update` + 저장 시점 불변식). 신규 삽입 갈래의 창은 어떤 락도 안 닫아
  유니크가 409 로 받는다 — `find_by(for_update=True)` 로도 안 닫힌다
  (`MembershipRepository.find_by` docstring 의 실측)
- 경계를 쥐고 부르는 쪽은 둘이다 — `RedeemStoreInvitationUsecase` 는 초대 소진과 부여가
  **정말로 갈리면 안 되는** 쓰기 둘이라 자기 때문에 연다. `CreateMembershipUsecase` 도 오늘
  쥐는데 같은 잣대를 대면 그쪽도 쓰기 하나다 — 이 판의 범위 밖이라 안 건드렸다(은수 판단
  대기). `TransferStoreOwnerUsecase` 는 2026-08-06 에 걷었다
- 회원·매장 선행 게이트는 **쓰는 갈래에만** 걸린다 — 게이트가 `create`/`update` 의 저장
  시점 불변식이기 때문이다. 멱등 반환과 이미 owner·active 인 승격은 그것을 지나지 않는다
  (`tests/integration/test_dashboard_member_api_db.py` 가 두 갈래를 고정한다)
"""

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
        # 구체 DB 클래스가 아닌 포트 추상만 주입받아 의존성 역전을 유지.
        self._membership_repository = membership_repository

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
        existing = self._membership_repository.find_by(member_id=member_id, store_id=store_id)
        if existing is None:
            return self._membership_repository.create(
                Membership.grant(member_id=member_id, store_id=store_id, role=role, now=now)
            )
        # 같은 역할이면 **쓰지 않는다** — 한 번 더 부르나 한 번 부르나 결과가 같다.
        if existing.is_active() and existing.has_role(role):
            return existing
        # TODO(은수, 2026-08-06): **매장의 owner 규칙을 정해야 한다** — 백로그 Q.
        #   여기가 2026-08-06 까지 `ACTIVE_MEMBERSHIP_ROLE_CONFLICT`(409)를 던졌다.
        #   뜻은 "역할 변경은 PATCH 로 가라"는 **안내**였는데(`c26390d` 의 메시지가 그렇게
        #   적혀 있었다), 두 창구가 같은 권한(`get_dashboard_admin_session`)이라 막아서
        #   지키는 것이 없었다. 그래서 걷고 덮어쓰게 둔다.
        #   NOTE 그 결과 **부여로도 owner 를 만들 수 있다.** 지금은 그것을 막을 근거가 어디에도
        #   없어서(DB 제약 0개, 코드는 오히려 "최소 1"과 다중 owner 를 지킨다) 막지 않는다.
        #   owner 를 몇으로 할지가 정해지면 이 자리가 그 규칙을 받는다.
        return self._membership_repository.update(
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
        existing = self._membership_repository.find_by(member_id=member_id, store_id=store_id)
        if existing is None:
            return self._membership_repository.create(
                Membership.grant(
                    member_id=member_id,
                    store_id=store_id,
                    role=StoreRole.OWNER,
                    now=now,
                )
            )
        # 이미 owner·active 여도 U 를 태운다 — 구 `transfer_store_owner` 의 무조건 UPDATE.
        return self._membership_repository.update(
            member_id=member_id,
            membership_id=existing.id,
            mutate=_reach(StoreRole.OWNER, now=now),
        )
