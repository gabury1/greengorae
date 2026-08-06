"""StoreInvitation 정본 포트 — 매장 연결 키 한 행.

**2026-08-02: 원자 셋(`issue`·`revoke`·`redeem`)을 걷고 정본 4슬롯으로 접었다.**

전 판본은 "CRUD 를 전부 비운다"고 적었고 근거는 *"세 동작이 전부 여러 행·여러 테이블에
걸쳐 있어 C/R/U/D 로 쪼개면 그 사이가 창이 된다"* 였다. **실 DB 로 재보니 대부분 거짓이다:**

    UNIQUE  pk_store_invitations                     (id)
    UNIQUE  uq_store_invitations_code_hash           (code_hash)
    UNIQUE  uq_store_invitations_open_per_store_role (store_id, invite_role)
                                                     WHERE used_at IS NULL AND revoked_at IS NULL

  · `issue` 의 "열린 초대 **일괄** 폐기" — 부분 UNIQUE 상 열린 초대는 (매장, 역할)당
    **최대 1행**이다. 일괄이 아니다.
  · `revoke` 의 "**조건부 다중행** UPDATE" — 같은 이유로 대상은 0 아니면 1이다.
  · "읽기 슬롯도 없다" — `code_hash` 에 **진짜 UNIQUE** 가 있다. `find_by` 가 성립하고,
    "열린 초대 찾기"는 새 슬롯이 아니라 `find_all` 의 필터 조합(`used_at=None, revoked_at=None`)이다.

남은 참은 하나뿐이었다: `redeem` 이 `memberships` 를 함께 쓴다는 것. 그건 **테이블이 둘이라
못 쪼갠 게 아니라 트랜잭션 경계가 어댑터에만 있어서** 한 메서드에 묶여 있던 것이고,
`UnitOfWork`(`ports/unit_of_work.py`)가 그 묶음을 진다.

**그래서 조율은 서비스로 올라간다.** 세 동작이 각각 이렇게 조립된다:

    발급(재발급 포함) — `application/membership/create_store_invitation_usecase.py`
        with uow:
            store = store_repository.find(store_id)     # 없으면 404, 상태는 아래 한 줄이 본다
            if not store.status.is_connectable: raise STORE_NOT_CONNECTABLE  # 조건은 enum
            open_ones = repo.find_all(store_id=…, invite_role=…, used_at=None, revoked_at=None)
            for open_one in open_ones:            # 부분 UNIQUE 상 0 또는 1
                repo.update(open_one.id, lambda i: i.revoke(now=now))
            repo.create(StoreInvitation.issue(…))   # 쿨다운 429 는 여기서 나온다

    폐기 — `application/membership/revoke_store_invitation_usecase.py`
        with uow:
            if not store_queries.exists(store_id): raise STORE_NOT_FOUND   # 404 계약
            open_ones = repo.find_all(store_id=…, invite_role=…, used_at=None, revoked_at=None)
            # 폐기는 만료된 것을 세지 않는다 — 그 판정은 엔티티에게 묻는다
            live = [i for i in open_ones if not i.is_expired(now)]
            for one in live:
                # 세는 값은 **잠근 뒤의 판정 결과**다(`StoreInvitation.is_open`).
                # `find_all` 은 잠그지 않으므로 여기까지 오는 사이에 소비될 수 있고,
                # 그때 `revoke` 는 no-op 이다 — `len(live)` 를 세면 거짓 보고가 된다.
                repo.update(one.id, lambda i: i.revoke(now=now))

    소비 — `application/membership/redeem_store_invitation_usecase.py`
        # 2026-08-06: 경계는 유스케이스가 쥔다.
        with uow:
            invitation = repo.find_by(code_hash=…)
            invitation.ensure_usable(now=now)          # 판정은 엔티티
            if not store.status.is_connectable: raise STORE_NOT_ACTIVE  # 조건은 enum
            if not member.is_usable(): raise MEMBER_NOT_ALLOWED         # 회원도 엔티티
            # 아래 콜백의 `use` 가 **잠긴 행 위에서** `ensure_usable` 을 다시 건다 —
            # 위 판정의 재판정이다.
            repo.update(invitation.id, lambda i: i.use(now=now))
            # 2026-08-02: `MembershipRepository.grant` 원자는 걷혔다. 같은 세 갈래
            # (신규·멱등·재활성)를 조립한 자리가 도메인 서비스로 옮겨졌다. 그쪽은
            # 경계를 안 여므로 이 블록 안에서 그대로 부른다(열면 중첩 거절이다).
            membership_grant_service.grant(member_id=…, …)

⚠️ **폐기 경로가 하나로 합쳐지는 것이 이 판의 핵심 이득이다.** 전에는 `revoke` 와
`issue` 안의 `_revoke_open_for_reissue` 가 각각 `.values(revoked_at=func.now())` 를 발행했다.
그래서 `revoked_at` 을 앱 시계로 옮기려는 시도가 clock 규약 §6 판정 (c)("같은 컬럼을 다른
쓰기 경로가 계속 DB 시계로 찍지 않는다")에서 막혔다. 경로가 하나면 그 판정이 성립한다.

⚠️ **판정을 슬롯 술어로 옮기지 마라.** `ensure_usable`(폐기·사용·만료 거절)은 엔티티 것이다.
전 판본은 그 규칙이 **세 벌**이었다 — 엔티티 · `redeem` 의 SELECT WHERE · 실패 진단 헬퍼.
게다가 그중 둘이 시계가 갈려 있었다(WHERE 는 `func.now()`, 진단은 `datetime.now`).
"""

from typing import Callable, Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.store_invitation import InviteCodeHash, StoreInvitation
from app.core.ports.repositories.store_scope import UNSET, Unset


@runtime_checkable
class StoreInvitationRepository(Protocol):
    # ------------------------------------------------------------------ #
    # C                                                                    #
    # ------------------------------------------------------------------ #

    def create(self, invitation: StoreInvitation) -> StoreInvitation:
        """연결 키 한 행을 만든다.

        구 `issue` 의 INSERT 부분이다. 그 슬롯은 "열린 초대 폐기 + INSERT" 를 한 메서드에
        묶고 있었는데, 폐기는 이제 `find_all`(열림 필터) + `update` 가 지고 두 문장을 한 트랜잭션에
        두는 것은 `UnitOfWork` 가 진다.

        ⚠️ **`created_at` 은 엔티티 값을 안 쓴다.** `server_default now()`(DB 시계)를 받는다 —
        30초 재발급 쿨다운 술어가 `created_at > now() - 30s` 로 **DB 시계끼리** 비교하기
        때문이다. `StoreInvitation.issue()` 가 앱 시계 값을 이미 채워 오므로, 엔티티 필드를
        그대로 옮기면 스팸 스로틀이 깨진다. 방향까지 실측돼 있다(2026-08-01 라이브 Postgres):
        앱 시계가 **뒤처지면** 30초를 못 채우고 새고, **앞서면** 30+Δ초 잡힌다.

        ⚠️ **쿨다운(30초)만은 구현이 진다.** 같은 매장 owner 키 연타 발급을 막는 술어가
        `created_at > now() - 30s` 로 **DB 시계끼리** 비교하는데, 그 컬럼은 방금 말한 대로
        어댑터가 일부러 안 쓰는 자리다. 판정을 부르는 쪽으로 올리면 앱 시계로 비교하게 되어
        skew 만큼 새거나 더 잡힌다. 층이 아니라 시계가 그 자리를 정한다.

        ⚠️ **동시 발급 경합도 같은 429 다**(2026-08-02 정정). 전 판본은 여기에 *"부분
        UNIQUE 위반은 IntegrityError 로 그대로 올라간다 — 구 `issue` 도 그 경합에서 같은
        예외를 냈다"* 고 적었는데 **뒷문장이 거짓이었다.** 구 `issue` 는 첫 문장이
        `select stores.status … FOR UPDATE` 라 매장 단위로 직렬화됐고, 뒤엣것은 락에서
        기다렸다 쿨다운에 걸려 429 를 받았다 — 유니크 위반에 닿을 수 없었다. 조율이
        usecase 로 올라가며 그 락이 잠그지 않는 R 슬롯이 되어 열린 경로다. 그래서 구현이
        그 제약 위반만 `INVITE_RATE_LIMITED` 로 번역해 계약을 되돌린다. 되살리는 다른
        길(매장 행 락)은 R 슬롯에 락 인자를 다는 포트 계약 변경이라 열지 않았다
        (`AirconRepository.delete` 의 같은 판단 · 은수 판단 대기).

        Returns:
            INSERT 의 `RETURNING` 행으로 **재구성한** 초대(정본 C 규칙). 입력 엔티티가
            아니다 — 위 `created_at` 이 DB 값이라 그 차이가 실재하고, 발급자 귀속은
            구현이 FK 를 피해 `None` 으로 낮췄을 수 있다.
        Raises:
            AppException: 쿨다운 안이면 MembershipErrorCode.INVITE_RATE_LIMITED. 같은
                (매장, 역할)에 열린 초대가 남아 `uq_store_invitations_open_per_store_role`
                이 걸릴 때도 **같은 코드**다(위 ⚠️). 부르는 쪽이 같은 트랜잭션에서
                `find_all`(열림 필터) → `update(revoke)` 를 먼저 하면 도달하지 않고, 남는
                경로는 동시 발급 경합뿐이다.
            IntegrityError: 그 밖의 제약 위반은 번역 없이 그대로 올라간다.
        """
        ...

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find_by(self, *, code_hash: InviteCodeHash) -> Optional[StoreInvitation]:
        """해시로 초대를 찾는다. 없으면 `None`.

        `uq_store_invitations_code_hash` 가 단건을 보장한다 — 그래서 `find_by` 다.

        ⚠️ **원본 키가 아니라 해시를 받는다.** 원본 → 해시 변환은 시크릿을 쥔 어댑터 몫이라
        포트가 원본을 받으면 그 지식이 계약에 샌다. 부르는 쪽은 해시를 넘긴다.

        ⚠️ **폐기·사용·만료된 초대도 그대로 돌려준다.** 술어로 거르지 않는다 —
        "쓸 수 있나"는 `StoreInvitation.ensure_usable(now)` 가 지는 도메인 판정이고,
        여기서 걸러 버리면 그 규칙이 SQL 에 두 벌째로 생긴다. 게다가 못 쓰는 이유마다
        에러 코드가 다른데(`INVITE_REVOKED`·`…_ALREADY_USED`·`…_EXPIRED`) 술어로
        거르면 그 구별이 사라져 전부 "없는 초대"가 된다.
        """
        ...

    def find_all(
        self,
        *,
        store_id: UUID,
        invite_role: StoreRole | Unset = UNSET,
        used_at: None | Unset = UNSET,
        revoked_at: None | Unset = UNSET,
    ) -> list[StoreInvitation]:
        """그 매장의 초대를 준다. 선택 필터로 좁힌다.

        **3어휘 규약**(`ports/repositories/store_scope.py`)이 이 자리를 그대로 표현한다:
          · `UNSET` — 술어를 안 건다(생략이 정상인 필터의 기본값)
          · `None`  — SQL NULL(`IS NULL`). `used_at`·`revoked_at` 이 nullable 이라 성립한다
          · 경계(`store_id`)는 기본값이 없다 — 생략이 곧 fail-open 이다

        그래서 "지금 그 매장·역할 자리를 차지한 초대"는 **새 슬롯이 아니라 필터 조합**이다:

            find_all(store_id=s, invite_role=r, used_at=None, revoked_at=None)

        그 술어는 부분 UNIQUE `uq_store_invitations_open_per_store_role` 의 `WHERE` 절과
        **글자 그대로 같다.** 그래서 결과는 0 아니면 1이다 — 타입은 `list` 지만 그 사실은
        DB 제약이 지고, 부르는 쪽이 그것에 기대도 된다.

        ⚠️ **만료를 거르는 축은 일부러 안 연다.** `expires_at` 필터를 두면 "쓸 수 있나"의
        일부가 SQL 로 내려간다. 만료 판정은 `StoreInvitation.is_expired(now)` 것이고
        경계(`<=`)도 거기 있다 — 필요한 쪽이 엔티티에게 묻는다.
        이 비대칭이 실제 사고 자리였다: 구 `revoke` 는 `expires_at > now()` 를 걸고
        구 `_revoke_open_for_reissue` 는 안 걸었는데(만료된 열린 행도 걷어야 부분 UNIQUE
        슬롯이 비므로), 그 차이가 **SQL 두 문장에 흩어져** 있었고 어댑터 주석이
        "원래부터 있었고 그대로 옮긴다"로 넘겼다. 필터를 안 여는 대신 그 차이는
        호출부의 `is_expired` 한 줄이 된다.

        ⚠️ **`used_at`/`revoked_at` 축은 `IS NULL` 만 말할 수 있다.** `UNSET`(안 봄)과
        `None`(비었음) 둘뿐이라 "값이 있는 것만"은 표현 못 한다. 오늘 그걸 원하는 호출자가
        없어서 안 열었다 — 생기면 그때 어휘를 정해라(`store_scope.py` 의 3어휘가 정본이다).
        """
        ...

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(
        self,
        invitation_id: UUID,
        mutate: Callable[[StoreInvitation], None],
    ) -> StoreInvitation:
        """비관적 락 5단계. 무엇이 옳은지는 엔티티가 판정한다.

        1. `SELECT … WHERE id FOR UPDATE` — 0행이면 도메인 예외.
           **매장 경계 arm 은 없다** — 초대는 매장에 매달렸지만 이 슬롯이 받는 id 는
           `find_all`/`find_by` 가 이미 경계를 확정하고 준 값이다.
        2. 잠근 행 → 엔티티 복원. **저장값 그대로.**
        3. `mutate(entity)` — `revoke(now)` 또는 `use(now)`.
        4. 저장 시점 불변식 없음(한 행으로 판정된다).
        5. 통짜 UPDATE + RETURNING → 그 행으로 재구성.

        ⚠️ **(1)이 잠근 행은 부르는 쪽이 읽었던 행과 다를 수 있다.** `find_all`/`find_by`
        는 잠그지 않으므로 그 사이에 소비·폐기가 커밋될 수 있고, (2)는 **그 바뀐 값을**
        복원한다. 그래서 콜백이 보는 것이 최신 상태이고, 전이 가드도 거기서 돈다 —
        `revoke` 는 이미 쓰인 행에 아무것도 안 하고(`StoreInvitation.is_open`), `use` 는
        `ensure_usable` 로 거절한다. 부르는 쪽이 "읽은 대로 됐다"고 가정하면 안 된다.

        구 `revoke` 와 `redeem` 의 소진 마킹이 이 슬롯으로 합쳐진다. 그 둘은 각각
        `.values(revoked_at=func.now())` · `.values(used_at=func.now())` 를 직접 발행하면서
        엔티티의 멱등 가드(`revoke` 의 `if self.revoked_at is None`)와 재사용 거절
        (`use` 의 `ensure_usable`)을 **SQL WHERE 로 복제**하고 있었다.

        ⚠️ **`revoked_at`·`used_at` 이 앱 시계로 바뀐다.** 통짜 UPDATE 라 엔티티가 정한 값을
        쓸 수밖에 없다. 그 이동이 성립하는 근거는 **폐기 쓰기 경로가 하나로 합쳐진다**는
        것이다(모듈 docstring). 옮기기 전에 clock 규약 §6 (a)(b)(c) 를 다시 재고
        `_TIMESTAMP_WRITERS` 와 §6 표를 함께 갱신하라 — 2026-08-01 실측으로 (a)(b)는
        통과였고 (c)만 두 경로 때문에 막혀 있었다.

        Raises:
            AppException: 대상이 없으면 `INVITE_INVALID`(오늘은 도달 불가 — 이 슬롯이
                받는 id 는 `find_by`/`find_all` 이 방금 준 값이다). 갈 수 없는 전이면
                콜백이 던진 것을 그대로 올린다
                (`INVITE_REVOKED`·`…_ALREADY_USED`·`…_EXPIRED`).
        """
        ...
