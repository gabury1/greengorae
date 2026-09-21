r"""adapters/outbound · PostgresRepository — `MembershipRepository` 의 Postgres 구현."""

from typing import Callable, Optional
from uuid import UUID

from sqlalchemy import func, insert, literal, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased, sessionmaker

from app.common.error import AppException, MembershipErrorCode
from app.core.adapters.outbound.persistence.support import membership_helpers
from app.core.adapters.outbound.persistence.support.member_clauses import usable_member
from app.core.adapters.outbound.persistence.orm.member import MemberRow, MembershipRow
from app.core.adapters.outbound.persistence.write_tx import read_tx, write_tx
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.membership import Membership
from app.core.domain.services.membership.membership_rules_service import MembershipRulesService
from app.core.ports.repositories.membership_repository import MembershipRepository


class PostgresMembershipRepository(MembershipRepository):
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        membership_rules_service: MembershipRulesService,
    ):
        self.session_factory = session_factory
        self.membership_rules_service = membership_rules_service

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

        엔티티는 호출자(조립)가 `Membership.grant` 로 세운다 — 이 파일은 그 팩토리를 부르지
        않는다.

        NOTE "유일한 INSERT"는 아니다. `memberships` 에 INSERT 하는 자리를 세는 명령:

            grep -rnE "insert into memberships|(pg_)?insert\\((memberships_t|memberships|MembershipRow)\\)" \\
                 app/ scripts/ --include=*.py --include=*.sh

        그 출력의 줄마다 범주가 다르고, 범주별로 뜻이 다르다:
            운영       이 슬롯 — 아래 저장 시점 게이트
                       (`ensure_member_and_store_connectable`)를 태우고 INSERT 한다.
            dev 전용   `dev_seed.ensure_dev_membership_context` — 엔티티를 안 거치고
                       `pg_insert(memberships_t)` 로 raw upsert 한다. container 가 무조건
                       배선하므로(`container.py` 의 `dev_seed_fn=`) "안 쓰는 코드"가 아니다.
            비-Python  `scripts/seed-live.sh` 는 `members` 만 넣는다(위 명령이 센다).
        이 슬롯이 지는 것은 **운영 경로의 단일성**이다 — 저장 시점 게이트를 안 태우는 두
        번째 운영 INSERT 를 다시 들이지 마라. 어휘·컬럼 규율은 dev 범주엔 안 걸리고,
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
                # 조회(헬퍼의 SQL, `FOR UPDATE`)와 판정(`MembershipRulesService`)을
                # 가르는 분업은 아래 U 의 `_ensure_save_invariants` 와 같다.
                membership_helpers.ensure_member_and_store_connectable(
                    session,
                    member_id=membership.member_id,
                    store_id=membership.store_id,
                    membership_rules_service=self.membership_rules_service,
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
        다(그 파일 docstring). `current_session()` 을 직접 보고 손으로 합류하면 그 판정법이
        이 한 자리에서 안 선다.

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
                #     NOTE `updated_at` 만 엔티티 값이 아니라 **DB 시계**(`func.now()`)다. 같은
                #     컬럼을 `create` 가 `server_default now()` 로 받고 있고
                #     `fetch_memberships` 의 정렬이 `created_at` 을 쓴다 — 여기서만 앱 시계를
                #     쓰면 한 컬럼이 두 시계로 갈린다.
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
        """mutate 전/후 스냅샷 비교. 순서가 계약이다 — 마지막-owner 방어가 먼저, 연결 검사가 나중."""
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
                membership_rules_service=self.membership_rules_service,
            )

    def _ensure_membership_not_last_owner(self, session, membership_id: UUID) -> None:
        # membership_helpers._fetch_has_last_owner_conflict와 같은 불변식을 '특정 소속 행' 기준으로
        # 조회한다(회원 단위가 아닌 membership 단위 변경 경로용). 두 곳이 다르다:
        #   ① 바깥 대상 — 저쪽은 member_id로 그 회원이 owner인 매장 전부를 스캔, 이쪽은 target.id로
        #      특정 membership 한 행만 본다(무엇을 검사하는가의 구조적 차이).
        #   ② 잔여 exclusion — 저쪽 `remaining_owner.member_id != member_id`, 이쪽 `!= target.id`.
        # (부수: 저쪽엔 .limit(1)이 있고 이쪽엔 없으나 동작 무해.)
        # 판정(남은 owner 0명이면 금지)은 `MembershipRulesService` 로 위임 — 두 조회 경로가 같은
        # 판정을 공유해, "찾았으면 던진다"를 두 곳에 따로 두지 않는다. 그 인스턴스를 부르려면
        # `self` 가 있어야 해서 이 메서드는 staticmethod 가 아니다.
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
        self.membership_rules_service.ensure_not_last_owner(has_no_remaining_active_owner=row is not None)
