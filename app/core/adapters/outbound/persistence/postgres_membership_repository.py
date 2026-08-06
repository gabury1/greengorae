r"""MembershipRepository 포트의 Postgres 어댑터 — 회원↔매장 소속 한 행.

`PostgresAdminMembershipRepository`(대시보드 채널 이름)에서 갈라져 나왔다. 돌려주는 것이
`MembershipView` 투영에서 `Membership` **엔티티**로 바뀌었고, 화면이 쓰던 조인 투영
(`store_name`·`store_status`)은 조회 구현(`postgres_membership_queries`)이 진다.

container 소유의 단일 `sessionmaker` 를 주입받는다 — `write_tx()` 로 연 `Session` 을
`membership_helpers` 의 `session` 매개변수에 그대로 넘긴다(그쪽 계약도 Session, Connection 이
아니다).

## 2026-08-02 — 원자 둘이 사라지고 C·R 이 열렸다

`grant`·`transfer_owner` 가 이 파일에서 걷혔다. 둘은 `Membership.grant` **팩토리를 직접
불렀고**(도메인 지식이 저장소 안에 있었다는 뜻), 그렇게 묶여 있던 이유는 원자성이 아니라
트랜잭션 경계가 어댑터에만 있어서였다. 그 경계를 `UnitOfWork` 가 조율 층으로 올리면서
조립은 응용 헬퍼로, 저장은 이 파일의 정본 슬롯 셋(`create`·`find_by`·`update`)으로 갈렸다.
그 조립은 2026-08-06 에 다시 도메인으로 올라갔다 —
`domain/services/membership/membership_grant_service.py` 의 `MembershipGrantService`.

⚠️ **`memberships` 로 가는 운영 INSERT 는 이제 이 파일의 `create` 뿐이다.** 공유 헬퍼
`membership_helpers.insert_membership` 이 두 번째 자리였는데, 그것을 부르던 원자 셋
(`grant`·`transfer_owner` · `StoreInvitationRepository.redeem`)이 같은 판에서 접히며 호출부가
0이 돼 함께 걷혔다. 그래서 `_ATOMIC_CREATE_SLOTS` 의 그 줄도 사라졌고, 남은 래칫은
`tests/unit/test_orm_conventions.py` 의 `_CANON_CRUD_ADAPTERS` C 칸 하나다 — 컬럼이 늘면
거기서 빨개진다. "운영"이 전부는 아니다: 범주별 목록과 세는 명령은 아래 `create` docstring 에
있다.

마지막-owner 방어(이 파일에 남은 `_ensure_membership_not_last_owner`, membership_id 기준)는
상관 `not exists` + 자기조인이라 `aliased()` 로 같은 테이블을 두 번 참조하고, 서브쿼리를
`select_from(alias).join(other_alias, on)` 으로 짠다(`aliased.__table__.join()` 은 missing
FROM-clause 로 죽는다).

DB 제약 위반(IntegrityError)·"마지막 owner" 불변식 위반은 `AppException(MembershipErrorCode.*)`
를 이 저장소가 직접 던진다(전용 도메인 예외 타입을 거치지 않는다) — membership 도메인이
소유하는 실패라 저장소가 직접 실어도 무방하다. HTTP 로의 실제 번역은 여전히 어댑터 경계
(`app.common.error.error_handler`) 한 곳의 몫이다(Exception 부품 §7).

⚠️ **`except IntegrityError` 절 둘의 도달 가능성이 서로 다르다**(2026-08-02 재측정):
  · **`create` — 도달한다.** 같은 `(member_id, store_id)` 로 두 요청이 동시에 신규 삽입하면
    `uq_memberships_member_id_store_id` 가 깨진다. 여기 "전 판본은 그 쌍을 공유 헬퍼의
    `SELECT … FOR UPDATE` 로 먼저 잠가 직렬화했다"고 적혀 있었는데 **그 설명이 틀렸다**
    (2026-08-06 실측): 신규 삽입 갈래에서는 그 술어에 매치하는 행이 0개고, **0행을 매치한
    `FOR UPDATE` 는 아무것도 잠그지 않는다.** 실제로 직렬화한 것은 구 원자가 맨 앞에서
    걸던 선행 게이트의 **부모 행 락**(`members`·`stores`)이다. 그 게이트는 지금도 이
    슬롯 안에 살아 있지만 자리가 **갈래를 고른 뒤**라 경쟁 창이 그 앞에 남는다 —
    그래서 `find_by(for_update=True)` 로는 이 창이 안 닫힌다(포트 docstring 의 NOTE).
    자동 테스트로는 여전히 안 재고 있다(동시 커밋 두 개가 필요하다).
  · **`update` — 오늘 도달 불가다.** 락이 아니라 **쓰는 값** 때문이다 — 아래 (5)의
    `.values()` 가 `member_id`/`store_id` 를 잠근 행에서 복원한 값 그대로 되쓴다. 자기
    행의 쌍을 자기가 다시 쓰는 것은 유니크를 깨지 않는다. 그 쌍을 옮기는 mutate 가 오면
    살아난다 — U 슬롯에 mutate 를 넣는 자리를 세는 명령:
        grep -rnE "membership_repository\.update\(" app/ --include=*.py
    그 쌍(`member_id`·`store_id`)을 만지는 자리를 세는 명령:
        grep -rnE "member_id|store_id" \
             app/core/domain/models/member/membership.py \
             app/core/application/membership/ --include=*.py
    읽는 법: 뒤 명령의 출력에서 **대입(`=`)이 있는 줄**을 찾아, `Membership.grant`
    팩토리 밖에서 `member_id`·`store_id` 를 다시 정하는 자리가 생겼는지 본다.
    ⚠️ 한쪽 키를 재대입하는 mutate(소속 매장 이전 류)도 유니크를 깨므로 **두 이름을
    같은 명령이 함께 훑어야 한다** — 좁히면 `store_id` 를 옮기는 줄이 출력에 아예
    안 나온다. 부재를 직접 grep 하지 않는 이유는 빈 출력이 "대입이 없다" 인지
    "경로·필드 이름이 바뀌었다" 인지 구별해 주지 않기 때문이다.
  어휘 위반(`ck_memberships_*`)으로 대신 때리는 것도 안 된다 — DTO 와
  `StoreRole`/`MembershipStatus` enum 이 그 앞에서 422 로 막는다.
  **이 절들을 지우면 초록인 채로 500 이 된다** — 지울 때는 커버리지가 아니라 이
  문단을 근거로 봐라.
⚠️ **`update` 의 (5-1) 0행 방어**도 그 자리 주석이 왜 오늘 도달 불가인지를 적고 있다
  (락 술어가 UPDATE 술어를 포함한다). 술어 한쪽만 손대면 그때 살아난다.
"""

from typing import Callable, Optional
from uuid import UUID

from sqlalchemy import func, insert, literal, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased, sessionmaker

from app.common.error import AppException, MembershipErrorCode
from app.core.adapters.outbound.persistence import membership_helpers
from app.core.adapters.outbound.persistence.member_clauses import usable_member
from app.core.adapters.outbound.persistence.orm.member import MemberRow, MembershipRow
from app.core.adapters.outbound.persistence.write_tx import read_tx, write_tx
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.membership import Membership
from app.core.domain.services.membership import membership_rules_service
from app.core.ports.repositories.membership_repository import MembershipRepository


class PostgresMembershipRepository(MembershipRepository):
    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _membership(row: RowMapping) -> Membership:
        """행 → 엔티티. **저장값 그대로** 옮긴다.

        표시 판정도 관용 강하도 없다 — 아래 U 슬롯이 이 엔티티를 통짜로 되쓰므로 여기서
        값을 손보면 읽기 전용 관용이 그대로 쓰기 파괴가 된다.
        """
        return Membership.model_validate(dict(row))

    def _reread(self, session, membership_id: UUID) -> Membership:
        """방금 쓴 행을 같은 트랜잭션에서 다시 세운다 — C 의 반환 경로.

        INSERT 쪽은 시각 두 컬럼을 DB 가 정하므로(`server_default now()`) 엔티티를 그대로
        돌려주면 앱이 만든 값과 저장된 값이 갈린다. **저장된 것을 돌려준다**가 규칙이다
        (정본 C 의 "RETURNING 행으로 재구성"과 같은 근거 — U 는 실제로 RETURNING 을 쓴다).
        """
        memberships = MembershipRow.__table__
        row = (
            session.execute(select(memberships).where(memberships.c.id == membership_id))
            .mappings()
            .one_or_none()
        )
        assert row is not None, "방금 쓴 소속 행을 같은 트랜잭션에서 못 읽었다"
        return self._membership(row)

    # ------------------------------------------------------------------ #
    # C                                                                    #
    # ------------------------------------------------------------------ #

    def create(self, membership: Membership) -> Membership:
        """세워진 엔티티를 새 행으로 넣고 되읽어 돌려준다.

        엔티티는 호출자(조립)가 `Membership.grant` 로 세운다 — 이 파일이 팩토리를 부르지
        않는 것이 2026-08-02 전환의 요지다.

        ⚠️ "유일한 INSERT"는 아니다. `memberships` 에 INSERT 하는 자리를 세는 명령:

            grep -rnE "insert into memberships|(pg_)?insert\\((memberships_t|memberships|MembershipRow)\\)" \\
                 app/ scripts/ --include=*.py --include=*.sh

        그 출력의 줄마다 범주가 다르고, 범주별로 뜻이 다르다:
            운영       이 슬롯 — 아래 저장 시점 게이트
                       (`ensure_member_and_store_connectable`)를 태우고 INSERT 한다.
            dev 전용   `dev_seed.ensure_dev_membership_context` — 엔티티를 안 거치고
                       `pg_insert(memberships_t)` 로 raw upsert 한다. container 가 무조건
                       배선하므로(`container.py` 의 `dev_seed_fn=`) "안 쓰는 코드"가 아니다.
            비-Python  `scripts/seed-live.sh` 는 `members` 만 넣는다(위 명령이 센다).
            dead       없다 — 호출부 0이던 `membership_helpers.insert_membership` 은
                       2026-08-02 에 지웠다(그 함수는 이 슬롯과 달리 저장 시점 게이트를
                       안 태웠다. 되살리지 마라).
        이 슬롯이 지는 것은 **운영 경로의 단일성**이다. 어휘·컬럼 규율은 dev 범주엔 안 걸리고,
        그 유보는 Member·Store 행과 같다.

        `created_at`/`updated_at` 을 **일부러 안 넣는다** → `server_default now()`(DB 시계).
        엔티티는 두 값을 들고 오지만 저장을 지시하지 않는다. 이 컬럼들이 소비되는 곳이
        `fetch_memberships` 의 정렬(`status asc, created_at desc, id desc`)과 wire 응답이고,
        같은 컬럼을 U 슬롯이 `func.now()` 로 찍고 있어 여기만 앱 시계로 옮기면 **한 컬럼이
        두 시계로 갈린다**(clock 규약 §6 판정 (c)).
        드리프트 래칫: `tests/unit/test_orm_conventions.py` 의 `_CANON_CRUD_ADAPTERS` 여섯째 칸.
        """
        memberships = MembershipRow.__table__
        try:
            with write_tx(self.session_factory) as session:
                # 저장 시점 불변식 — 회원 active·미탈퇴, 매장 존재·연결 가능 운영 상태.
                # 조회(헬퍼의 SQL, `FOR UPDATE`)와 판정(`membership_rules_service` 순수 함수)을
                # 가르는 분업은 아래 U 의 `_ensure_save_invariants` 와 같다.
                membership_helpers.ensure_member_and_store_connectable(
                    session,
                    member_id=membership.member_id,
                    store_id=membership.store_id,
                )
                session.execute(
                    insert(memberships).values(
                        id=membership.id,
                        member_id=membership.member_id,
                        store_id=membership.store_id,
                        store_role=membership.store_role.value,
                        status=membership.status.value,
                    )
                )
                return self._reread(session, membership.id)
        except IntegrityError as exc:
            raise AppException(MembershipErrorCode.MEMBERSHIP_CONFLICT) from exc

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find_by(self, *, member_id: UUID, store_id: UUID, for_update: bool = False) -> Optional[Membership]:
        """자연키 `(member_id, store_id)` 로 한 건. 없으면 None. **상태로 거르지 않는다.**

        단건을 `| None` 으로 주장하는 근거는 `uq_memberships_member_id_store_id`(조건 없는
        UNIQUE)뿐이다 — 그래서 `.first()` 가 아니라 `.one_or_none()` 이다. 그 보장이 무너지는
        날 `.first()` 는 둘 중 하나를 조용히 고르지만 `.one_or_none()` 은 터진다.

        **주변 `UnitOfWork` 세션에 합류한다** — `read_tx()` 로. 합류하지 않으면 이 읽기가
        조립의 뒤따르는 쓰기와 다른 스냅샷을 보고, `with uow:` 로 묶은 뜻이 없어진다.
        읽기 슬롯이 `write_tx()` 를 쓰지 않는 규율("어느 헬퍼를 쓰는지가 곧 읽기/쓰기
        구분") 은 그대로 지킨다 — 합류하는 읽기를 받으려고 이름을 나눠 둔 것이 `read_tx`
        다(그 파일 docstring). 전 판본은 `current_session()` 을 직접 보고 손으로 합류했는데,
        그러면 그 판정법이 이 한 자리에서 안 선다.

        `for_update` 는 포트 docstring 이 계약을 진다 — 오늘 켜는 호출부는 없다.
        """
        memberships = MembershipRow.__table__
        statement = select(memberships).where(
            memberships.c.member_id == member_id,
            memberships.c.store_id == store_id,
        )
        if for_update:
            # 고칠 셈으로 읽는 자리 — 커밋까지 이 행을 쥔다(포트 docstring). 매치하는 행이
            # 없으면 잠기는 것도 없다: 신규 삽입 경합은 이것으로 안 막힌다.
            statement = statement.with_for_update()
        with read_tx(self.session_factory) as session:
            row = session.execute(statement).mappings().one_or_none()
        return None if row is None else self._membership(row)

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(
        self,
        *,
        member_id: UUID,
        membership_id: UUID,
        mutate: Callable[[Membership], None],
    ) -> Membership:
        """비관적 락 5단계. 결합 PATCH(role+status)가 한 트랜잭션으로 남는다."""
        memberships = MembershipRow.__table__
        try:
            with write_tx(self.session_factory) as session:
                # (1) 경계 술어를 락 술어에 함께 건다 — `member_id` 를 WHERE 에 넣어 남의
                #     소속을 오조작하는 것을 원천 차단하면서 잠근다. 잠그고 나서 파이썬으로
                #     비교하면 그 사이가 TOCTOU 창이다.
                locked = (
                    session.execute(
                        select(memberships)
                        .where(memberships.c.id == membership_id, memberships.c.member_id == member_id)
                        .with_for_update()
                    )
                    .mappings()
                    .one_or_none()
                )
                if locked is None:
                    raise AppException(MembershipErrorCode.MEMBERSHIP_NOT_FOUND)

                # (2) 잠근 행 → 엔티티 복원. 저장값 그대로. **조립이 `find_by` 로 읽은 값을
                #     되쓰지 않는다** — 그래서 그 읽기가 낡아도 통짜 UPDATE 가 남의 갱신을
                #     되감지 않는다(잃는 것은 판정의 신선도뿐이고, 그때는 아래 (3)의 엔티티
                #     전이가 거절한다).
                entity = self._membership(locked)
                before = entity.model_copy(deep=True)

                # (3) 호출자가 준 콜백.
                mutate(entity)

                # (4) 저장 시점 불변식 — 한 행으로는 판정할 수 없는 규칙 둘.
                self._ensure_save_invariants(session, before=before, after=entity)

                # (5) 통짜 UPDATE + RETURNING. `memberships` 7컬럼 중 식별자를 뺀 6개를 전부
                #     적는다. 빠진 컬럼은 지워지는 게 아니라 **갱신이 조용히 유실**된다.
                #     드리프트 래칫: tests/unit/test_orm_conventions.py 의 `_CANON_CRUD_ADAPTERS`.
                #
                #     ⚠️ `updated_at` 만 엔티티 값이 아니라 **DB 시계**(`func.now()`)다. 같은
                #     컬럼을 `create` 가 `server_default now()` 로 받고 있고
                #     `fetch_memberships` 의 정렬이 `created_at` 을 쓴다 — 여기서만 앱 시계를
                #     쓰면 한 컬럼이 두 시계로 갈린다. 구 `update_membership` 도
                #     `updated_at=func.now()` 였다(이 슬롯화는 그 값을 안 건드린다).
                row = (
                    session.execute(
                        update(memberships)
                        .where(memberships.c.id == membership_id)
                        .values(
                            member_id=entity.member_id,
                            store_id=entity.store_id,
                            store_role=entity.store_role.value,
                            status=entity.status.value,
                            created_at=entity.created_at,
                            updated_at=func.now(),
                        )
                        .returning(*memberships.c)
                    )
                    .mappings()
                    .first()
                )
                # (5-1) 오늘은 도달 불가다 — (1)의 락 술어가 (5)의 술어를 포함한다. 그래도
                #     막는 이유는 두 술어 중 한쪽만 손대는 것이 실제로 일어나는 변경이기
                #     때문이다. 그 순간 여기가 0행이 되고, 방어가 없으면 아래 복원이
                #     TypeError 로 터져 타입 있는 404 가 무번역 500 으로 열화한다.
                if row is None:
                    raise AppException(MembershipErrorCode.MEMBERSHIP_NOT_FOUND)
        except IntegrityError as exc:
            raise AppException(MembershipErrorCode.MEMBERSHIP_CONFLICT) from exc
        # (6) 갱신된 행으로 재구성해 반환.
        return self._membership(row)

    # ------------------------------------------------------------------ #
    # (4) 저장 시점 불변식                                                  #
    # ------------------------------------------------------------------ #

    def _ensure_save_invariants(self, session, *, before: Membership, after: Membership) -> None:
        """mutate 전/후 스냅샷 비교. 순서는 구 `update_membership` 그대로다(방어 먼저, 연결 검사 나중)."""
        # ① 활성 owner 에서 벗어나는(강등 또는 비활성) 변경이면 마지막 owner 방어.
        if before.has_role(StoreRole.OWNER) and before.is_active():
            if not after.has_role(StoreRole.OWNER) or not after.is_active():
                self._ensure_membership_not_last_owner(session, before.id)

        # ② 비활성 → active 재활성화 시에만 연결 가능성 검증.
        if after.is_active() and not before.is_active():
            membership_helpers.ensure_member_and_store_connectable(
                session,
                member_id=before.member_id,
                store_id=before.store_id,
            )

    @staticmethod
    def _ensure_membership_not_last_owner(session, membership_id: UUID) -> None:
        # membership_helpers._fetch_has_last_owner_conflict와 같은 불변식을 '특정 소속 행' 기준으로
        # 조회한다(회원 단위가 아닌 membership 단위 변경 경로용). 두 곳이 다르다:
        #   ① 바깥 대상 — 저쪽은 member_id로 그 회원이 owner인 매장 전부를 스캔, 이쪽은 target.id로
        #      특정 membership 한 행만 본다(무엇을 검사하는가의 구조적 차이).
        #   ② 잔여 exclusion — 저쪽 `remaining_owner.member_id != member_id`, 이쪽 `!= target.id`.
        # (부수: 저쪽엔 .limit(1)이 있고 이쪽엔 없으나 동작 무해.)
        # 판정(남은 owner 0명이면 금지)은 membership_rules_service로 위임 — 두 조회 경로가 같은
        # 순수 함수를 공유해, "찾았으면 던진다"를 두 곳에 따로 두지 않는다.
        target = aliased(MembershipRow, name="target")
        remaining_owner = aliased(MembershipRow, name="remaining_owner")
        remaining_member = aliased(MemberRow, name="remaining_member")
        remaining = (
            select(literal(1))
            .select_from(remaining_owner)
            .join(remaining_member, remaining_member.id == remaining_owner.member_id)
            .where(
                remaining_owner.store_id == target.store_id,
                remaining_owner.id != target.id,
                remaining_owner.store_role == "owner",
                remaining_owner.status == "active",
                usable_member(remaining_member),
            )
        )
        row = (
            session.execute(
                select(target.store_id).where(
                    target.id == membership_id,
                    target.store_role == "owner",
                    target.status == "active",
                    ~remaining.exists(),
                )
            )
            .mappings()
            .first()
        )
        membership_rules_service.ensure_not_last_owner(has_no_remaining_active_owner=row is not None)
