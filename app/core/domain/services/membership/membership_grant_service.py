"""domain · Service — 소속을 **부여**할 때 무엇이 옳은가. 신규·멱등·재활성·승격의 갈래가 여기 있다.

부여 한 번이 이미 있는 소속을 어떻게 다루는지를 이 서비스가 정한다. 저장소는 그 결정을
모르고(정본 슬롯 C·R·U 만 안다), 유즈케이스는 순서와 트랜잭션 경계만 짠다.

**여기가 도메인인 이유** — 유니크 제약(`uq_memberships_member_id_store_id`)은 *"한 (회원,
매장)에 소속이 둘일 수 없다"* 까지만 말한다. 그 제약을 만족시키는 길은 여럿이고, 어느 쪽을
고르는지가 업무 규칙이다:

  ㉠ 없으면 만들고, 보관돼 있으면 되살리고, 활성이면 멱등이다   ← `grant` 가 고른 것
  ㉡ 있으면 무조건 거절한다(409)

㉠은 "내보냈던 직원이 돌아오면 다시 붙일 수 있어야 한다"에서 나온다. 이 파일을 지우면
그 결정이 코드에서 사라진다 — 제약은 DB 에 남지만 *보관된 소속은 되살아난다* 는 사실은
아무 데도 안 적힌 게 된다.

**왜 생겼나.** 2026-08-02 전까지 이 조립은 저장소 원자 둘(`MembershipRepository.grant` ·
`transfer_owner`) **안**에 있었다. 그래서 `Membership.grant` 팩토리를 어댑터가 직접 불렀고
("새 소속은 무슨 상태로 태어나는가"를 저장소가 알고 있었다), 재활성·승격의 전이 순서도
어댑터 코드였다. 묶여 있던 이유는 원자성이 아니라 **트랜잭션 경계가 어댑터에만 있어서**다 —
`UnitOfWork` 가 그 경계를 위로 올렸다. 그 뒤 조립은 `application/membership/membership_grants.py`
라는 응용 헬퍼로 잠깐 살았고, 2026-08-06 에 여기로 올라왔다(은수 지적: *"원자성을 갖는
동작은 최대한 도메인 서비스로 빼두려고 하거든"*).

- 포트를 주입받으므로 클래스다(`Service.md` §1). 저장이든 조회든 어댑터를 직접 모른다
- `_reach` 는 상태가 없으므로 **모듈 함수**다(§1 의 반대 갈래) — 포트도 인스턴스도
  필요 없이 콜백 하나를 세우는 순수 조립이다
- **경계를 열지 않는다**(`Service.md` §8 판별식의 **둘째** 줄). 두 메서드 다 `UnitOfWork` 를
  인자로도 받지 않는다. 몸이 `find_by` → `create`/`update` 로 보이지만 그 `find_by` 는
  **어느 갈래를 탈지 고르는 조회**고, 잠그고 다시 재는 일은 `update` 슬롯 **안**에 있다
  (`with_for_update` + 저장 시점 불변식) — 이 층의 경계 안은 사실상 쓰기뿐이라 원자성이지
  규칙이 아니다. 그리고 초대 소비
  (`RedeemStoreInvitationUsecase`)가 **자기 경계 안에서** 이것을 부르므로, 여기서 또 열면
  중첩이라 `UnitOfWork` 가 `RuntimeError` 로 거절한다.
  그래서 응용 헬퍼 시절 존재하던 `grant`/`grant_in_transaction` 쌍이 하나로 접혔다:
  경계를 안 여는 것이 이제 기본이라 이름에 그것을 적을 이유가 없다
- **부르는 쪽이 `UnitOfWork` 를 쥐고 있어야 한다.** 두 메서드 다 안에서 `find_by` 뒤에
  `create`/`update` 를 붙이므로, 경계 밖에서 부르면 슬롯들이 각자 커밋해 그 사이가 남에게
  열린다. 경계 안이면 저장소 슬롯은 자기 트랜잭션을 새로 열지 않고 합류한다
  (`write_tx` · `find_by` 의 `current_session`). 쥐는 쪽은 셋이다 —
  `CreateMembershipUsecase` · `TransferStoreOwnerUsecase` · `RedeemStoreInvitationUsecase`
  (셋 다 유즈케이스가 연다)

NOTE **화면 투영은 그 블록 밖에서 읽는다.** `read_membership` 은 조회 포트를 타고 그쪽은
자기 세션을 연다 — 커밋 전에 부르면 방금 쓴 행이 안 보인다. 그 순서는 유즈케이스가 진다.

## 두 메서드가 갈리는 자리는 "이미 활성일 때" 하나뿐이다

  · `grant` — **같으면 멱등, 다르면 덮어쓴다.** 같은 역할이면 쓰지 않고 그대로 돌려주고,
    다른 역할이면 `_reach` 로 옮긴다. 2026-08-06 까지는 다른 역할을 409 로 거절했는데,
    그 뜻이 "역할 변경은 PATCH 로 가라"는 **안내**였고 두 창구가 같은 권한이라 막아서
    지키는 것이 없었다(아래 `grant` 의 TODO · 백로그 Q).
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
걸면 그 규칙이 조회 권한 검사로 변질된다. 그리고 그 조회를 이 층으로 끌어올리려면
매장을 엔티티로 재구성해야 하는데, 그건 `StoreQueries.exists` docstring 이 이름으로 거절한
방향이다(재구성 실패라는 새 실패 모드를 물려받는다). 두 갈래 다
`tests/integration/test_dashboard_member_api_db.py` 가 고정한다.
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
    구 어댑터의 재활성 갈래가 같은 순서였고(그쪽 주석이 그 이유를 적고 있었다), 그 앎이
    여기로 올라왔다. 이미 그 상태면 아무것도 안 부른다 — 엔티티는 멱등 재전이를
    `MEMBERSHIP_CONFLICT` 로 거부하므로, 부르면 구 계약이 조용히 바뀐다
    (`application/membership/membership_mutations.py` 의 NOTE 와 같은 판단).

    상태가 없어 클래스에 담지 않는다(`Service.md` §1) — 포트도 인스턴스도 안 쓴다.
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

        NOTE **경계를 안 연다.** 트랜잭션 밖에서 부르면 세 슬롯이 각자 커밋한다 —
        `find_by` 와 `create`/`update` 사이가 남에게 열린다. 초대 소비 유스케이스가 그 창을
        닫으려고 **자기** `with self._unit_of_work:` 안에서 이것을 부른다(소진만 커밋되고
        소속이 안 생기는 모양을 막는다). **부르는 쪽이 `UnitOfWork` 를 쥐고 있는지 확인해라.**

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

        `from_member_id` 인자가 없다. 기존 owner 를 강등하지 않기 때문이다(모듈 docstring) —
        점유자 0인 파라미터를 미리 두면 다음 사람이 그것을 채우려다 계약을 조용히 바꾼다.

        NOTE **경계를 안 연다** — `grant` 와 같은 이유다. 부르는 쪽이 `UnitOfWork` 를
        쥐고 있는지 확인해라.
        """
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
