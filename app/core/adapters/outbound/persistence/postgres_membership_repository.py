r"""MembershipRepository 포트의 Postgres 어댑터 — 회원↔매장 소속 한 행.

`PostgresAdminMembershipRepository`(대시보드 채널 이름)에서 갈라져 나왔다. 돌려주는 것이
`DashboardMembership` 투영에서 `Membership` **엔티티**로 바뀌었고, 화면이 쓰던 조인 투영
(`store_name`·`store_status`)은 조회 구현(`postgres_admin_queries`)이 진다.

container 소유의 단일 `sessionmaker` 를 주입받는다 — `write_tx()` 로 연 `Session` 을
`membership_helpers` 의 `session` 매개변수에 그대로 넘긴다(그쪽 계약도 Session, Connection 이
아니다). `memberships` INSERT 는 이 파일에 없다 — 이 파일의 원자 둘은 공유 헬퍼
`membership_helpers.insert_membership` 을 부른다(그 docstring 이 운영/dev/비-Python 범주와
세는 명령을 들고 있다 — "유일한 INSERT"가 아니다).

마지막-owner 방어(이 파일에 남은 `_ensure_membership_not_last_owner`, membership_id 기준)는
상관 `not exists` + 자기조인이라 `aliased()` 로 같은 테이블을 두 번 참조하고, 서브쿼리를
`select_from(alias).join(other_alias, on)` 으로 짠다(`aliased.__table__.join()` 은 missing
FROM-clause 로 죽는다).

DB 제약 위반(IntegrityError)·"마지막 owner" 불변식 위반은 `AppException(MemberErrorCode.*)`
를 이 저장소가 직접 던진다(전용 도메인 예외 타입을 거치지 않는다) — membership 도메인이
소유하는 실패라 저장소가 직접 실어도 무방하다. HTTP 로의 실제 번역은 여전히 어댑터 경계
(`app.common.error.error_handler`) 한 곳의 몫이다(Exception 부품 §7).

⚠️ **그물이 안 걸린 자리 둘을 적어 둔다**(2026-08-01 커버리지 실측. 나머지 갈래
 — `grant` 신규·재활성·멱등, `transfer_owner` 신규·재활성·승격, `update` 의 결합 PATCH·
마지막 owner·경계 404 — 는 `tests/integration/test_dashboard_member_api_db.py` 가 잰다):
  · **세 `except IntegrityError` 절**(`grant` · `transfer_owner` · `update`). 오늘 도달하려면
    두 트랜잭션이 같은 `(member_id, store_id)` 로 동시에 커밋해
    `uq_memberships_member_id_store_id` 를 깨야 한다. 셋의 도달 불가 이유는 **같지 않다**:
      – `grant` · `transfer_owner`(원자 둘)는 `lock_member_store_membership` 으로 그 쌍을
        `FOR UPDATE` 로 먼저 잠근다 — 경쟁자가 있으면 대기했다가 그쪽 결과를 읽는다.
      – `update` 는 **원자가 아니고 그 쌍을 잠그지도 않는다**(락 술어가 `id` + `member_id`
        다). 여기서 못 깨지는 이유는 락이 아니라 **쓰는 값**이다 — 아래 (5)의 `.values()` 가
        `member_id`/`store_id` 를 잠근 행에서 복원한 값 그대로 되쓴다. 자기 행의 쌍을 자기가
        다시 쓰는 것은 유니크를 깨지 않는다. 그 쌍을 옮기는 mutate 가 오면 살아난다 —
        U 슬롯에 mutate 를 넣는 자리를 세는 명령:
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
  · **`update` 의 (5-1) 0행 방어.** 그 자리 주석이 왜 오늘 도달 불가인지를 적고 있다
    (락 술어가 UPDATE 술어를 포함한다). 술어 한쪽만 손대면 그때 살아난다.
"""

from datetime import datetime
from typing import Callable
from uuid import UUID

from sqlalchemy import func, literal, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased, sessionmaker

from app.common.error import AppException, MemberErrorCode
from app.core.adapters.outbound.persistence import membership_helpers
from app.core.adapters.outbound.persistence.member_clauses import usable_member
from app.core.adapters.outbound.persistence.orm.member import MemberRow, MembershipRow
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.membership import Membership
from app.core.domain.services.member import membership_rules_service
from app.core.ports.repositories.membership_repository import MembershipRepository


class PostgresMembershipRepository(MembershipRepository):
    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _membership(row: RowMapping) -> Membership:
        """행 → 엔티티. **저장값 그대로**(`membership_helpers.restore_membership` 과 같은 규율)."""
        return Membership.model_validate(dict(row))

    def _reread(self, session, membership_id: UUID) -> Membership:
        """방금 쓴 행을 같은 트랜잭션에서 다시 세운다 — 원자 두 개의 반환 경로.

        INSERT 쪽은 시각 두 컬럼을 DB 가 정하므로(`server_default now()`) 엔티티를 그대로
        돌려주면 앱이 만든 값과 저장된 값이 갈린다. UPDATE 쪽도 `updated_at` 이 `func.now()` 라
        같은 이유다. **저장된 것을 돌려준다**가 규칙이다(정본 C 의 "RETURNING 행으로 재구성"과
        같은 근거).
        """
        rows = MembershipRow.__table__
        row = session.execute(select(rows).where(rows.c.id == membership_id)).mappings().one_or_none()
        assert row is not None, "방금 쓴 소속 행을 같은 트랜잭션에서 못 읽었다"
        return self._membership(row)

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
        """부여 — 보관된 행이 있으면 되살리고, 없으면 새로 만든다. **재활성 분기가 자기 안에 있다.**

        별도 `reactivate` 원자를 두면 선행 게이트(`ensure_member_and_store_connectable`)가 두
        벌로 갈리고, "있으면 재활성 없으면 생성"의 판정과 실행 사이가 창이 된다.
        """
        rows = MembershipRow.__table__
        try:
            with write_tx(self.session_factory) as session:
                membership_helpers.ensure_member_and_store_connectable(
                    session,
                    member_id=member_id,
                    store_id=store_id,
                )
                existing = membership_helpers.lock_member_store_membership(session, member_id, store_id)

                if existing is None:
                    # 신규 — 엔티티 팩토리가 식별자·상태를 정한다.
                    entity = Membership.grant(
                        member_id=member_id,
                        store_id=store_id,
                        role=role,
                        now=now,
                    )
                    membership_helpers.insert_membership(session, entity)
                    return self._reread(session, entity.id)

                entity = membership_helpers.restore_membership(existing)
                if entity.is_active():
                    # 이미 활성이면 멱등 — 요청 역할이 기존과 다르면 충돌로 거부한다.
                    # 조회(위 lock)와 판정(아래 도메인 서비스)을 가른다.
                    membership_rules_service.ensure_active_membership_role_matches(
                        current_role=entity.store_role.value,
                        requested_role=role.value,
                    )
                    return entity

                # 비활성 소속 행이 있으면 새로 만들지 않고 재활성화(같은 매장 중복 행 누적 방지).
                # 순서가 중요하다 — `change_role` 은 살아 있지 않은 소속을 거부하므로 되살리기가 먼저다.
                entity.reactivate(now=now)
                if not entity.has_role(role):
                    entity.change_role(role, now=now)
                # 부분 UPDATE 다(통짜가 아니다) — 재활성이 건드리는 것은 이 둘뿐이고, 구
                # `create_or_reactivate_membership_in_tx`(2026-08-01 에 걷혔다) 의 문장과
                # 같다. `updated_at` 은
                # DB 시계 유지(`insert_membership` 주석의 §6 판정 (c)와 같은 근거).
                session.execute(
                    update(rows)
                    .where(rows.c.id == entity.id)
                    .values(
                        store_role=entity.store_role.value,
                        status=entity.status.value,
                        updated_at=func.now(),
                    )
                )
                return self._reread(session, entity.id)
        except IntegrityError as exc:
            raise AppException(MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT) from exc

    def transfer_owner(
        self,
        *,
        store_id: UUID,
        member_id: UUID,
        now: datetime,
    ) -> Membership:
        """그 매장의 owner 자리를 이 회원에게 준다 — 없으면 만들고, 있으면 승격한다.

        기존 owner 는 강등하지 않는다(스키마상 다중 owner 허용) — 그래서 `from_member_id`
        인자가 없다. 포트 docstring 참조.
        """
        rows = MembershipRow.__table__
        try:
            with write_tx(self.session_factory) as session:
                membership_helpers.ensure_member_and_store_connectable(
                    session,
                    member_id=member_id,
                    store_id=store_id,
                )

                # 대상 회원의 해당 매장 소속이 이미 있으면 owner로 승격, 없으면 새로 삽입(upsert 성격).
                target = membership_helpers.lock_member_store_membership(session, member_id, store_id)
                if target is None:
                    entity = Membership.grant(
                        member_id=member_id,
                        store_id=store_id,
                        role=StoreRole.OWNER,
                        now=now,
                    )
                    membership_helpers.insert_membership(session, entity)
                    return self._reread(session, entity.id)

                entity = membership_helpers.restore_membership(target)
                # 되살리기가 먼저다 — `change_role` 은 보관된 소속을 거부한다.
                if not entity.is_active():
                    entity.reactivate(now=now)
                if not entity.has_role(StoreRole.OWNER):
                    entity.change_role(StoreRole.OWNER, now=now)
                # 이미 owner·active 여도 문장은 그대로 발행한다 — 구 `transfer_store_owner` 가
                # 조건 없이 UPDATE 해 `updated_at` 을 올렸다. 계약을 조용히 바꾸지 않는다.
                session.execute(
                    update(rows)
                    .where(rows.c.id == entity.id)
                    .values(
                        store_role=entity.store_role.value,
                        status=entity.status.value,
                        updated_at=func.now(),
                    )
                )
                return self._reread(session, entity.id)
        except IntegrityError as exc:
            raise AppException(MemberErrorCode.DASHBOARD_OWNER_TRANSFER_CONFLICT) from exc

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
        """비관적 락 5단계. 결합 PATCH(role+status)가 한 트랜잭션으로 남는다."""
        rows = MembershipRow.__table__
        try:
            with write_tx(self.session_factory) as session:
                # (1) 경계 술어를 락 술어에 함께 건다 — `member_id` 를 WHERE 에 넣어 남의
                #     소속을 오조작하는 것을 원천 차단하면서 잠근다. 잠그고 나서 파이썬으로
                #     비교하면 그 사이가 TOCTOU 창이다.
                locked = (
                    session.execute(
                        select(rows)
                        .where(rows.c.id == membership_id, rows.c.member_id == member_id)
                        .with_for_update()
                    )
                    .mappings()
                    .one_or_none()
                )
                if locked is None:
                    raise AppException(MemberErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND)

                # (2) 잠근 행 → 엔티티 복원. 저장값 그대로.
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
                #     컬럼을 `grant`·`transfer_owner`·`insert_membership` 이 전부 DB 시계로
                #     찍고 있고 `fetch_memberships` 의 정렬이 `created_at` 을 쓴다 — 여기서만
                #     앱 시계를 쓰면 한 컬럼이 두 시계로 갈린다. 구 `update_membership` 도
                #     `updated_at=func.now()` 였다(이 슬롯화는 그 값을 안 건드린다).
                row = (
                    session.execute(
                        update(rows)
                        .where(rows.c.id == membership_id)
                        .values(
                            member_id=entity.member_id,
                            store_id=entity.store_id,
                            store_role=entity.store_role.value,
                            status=entity.status.value,
                            created_at=entity.created_at,
                            updated_at=func.now(),
                        )
                        .returning(*rows.c)
                    )
                    .mappings()
                    .first()
                )
                # (5-1) 오늘은 도달 불가다 — (1)의 락 술어가 (5)의 술어를 포함한다. 그래도
                #     막는 이유는 두 술어 중 한쪽만 손대는 것이 실제로 일어나는 변경이기
                #     때문이다. 그 순간 여기가 0행이 되고, 방어가 없으면 아래 복원이
                #     TypeError 로 터져 타입 있는 404 가 무번역 500 으로 열화한다.
                if row is None:
                    raise AppException(MemberErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND)
        except IntegrityError as exc:
            raise AppException(MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT) from exc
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
