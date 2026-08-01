"""Postgres 어댑터 공유 헬퍼 — 멤버십 조회·생성·"마지막 owner" 보증.

회원 저장소(`PostgresMemberRepository`)·멤버십 저장소(`PostgresMembershipRepository`)·
초대 저장소(`PostgresStoreInvitationRepository`)·조회 구현(`PostgresAdminQueries`)이
**같은 트랜잭션(session) 안에서** 쓰는 멤버십 조회/생성/방어 로직을 한곳에 둔다. 과거엔
회원 저장소가 멤버십 저장소의 private 메서드를 `self._memberships._fetch_memberships(...)`
처럼 직접 호출해 두 저장소가 서로를 알았다 — 그 결합을 끊기 위해 `row_converters.py` 와
같은 선례를 따라 이 모듈로 끌어올렸다.

이 파일의 `insert_membership` 은 **초대 소비(`StoreInvitationRepository.redeem`)가 부르는
`memberships` INSERT** 다. 2026-08-02 전에는 저장소 원자 둘(`grant`·`transfer_owner`)도 이
함수를 불렀는데, 그 둘이 정본 슬롯으로 접히면서 대시보드 부여 경로는
`PostgresMembershipRepository.create` 의 INSERT 를 탄다.
⚠️ **"유일한 INSERT" 가 아니다.** 범주별 목록과 세는 명령은 `insert_membership` 의
docstring 에 있다 — 여기서 개수를 세지 않는다. (2026-08-01: 전 판본이 이 자리에 "INSERT
하는 문장은 하나다" 라고 적었고, 같은 파일 258줄 아래가 그것을 반박하고 있었다. 먼저 읽히는
쪽이 거짓이면 컬럼을 늘리는 사람이 `dev_seed` 의 raw upsert 를 안 고치고 지나간다.)

- 클래스 상태에 기대지 않는다 — 전부 `session`(SQLAlchemy `Session`)을 인자로 받는 모듈 함수다.
  호출자(`PostgresMemberRepository`·`PostgresMembershipRepository`·
  `PostgresStoreInvitationRepository`)가 `write_tx()`로
  연 `Session`을 그대로 넘긴다 — Connection이 아니라 Session이 실제 계약이다. Core
  `select()`/`insert()`/`update()` 표현식은 `Session.execute()`에서도 `Connection.execute()`와
  동일하게 동작해 이 함수들을 그대로 재사용할 수 있다.
- SQL·트랜잭션 사용 방식은 바뀌지 않았다(같은 쿼리, 같은 순서, 같은 락).
- **이 파일은 판정하지 않는다.** 조회(및 `FOR UPDATE` 락)와 저장만 지고, "마지막
  owner"·"연결 가능"·"역할 멱등"처럼 조회 결과로 결정되는 규칙은 전부
  `membership_rules_service`의 순수 함수에 위임한다 — 그 함수들이 조회 결과를 bool/str
  인자로만 받고 실패 시 `AppException`을 던진다. HTTP로의 번역은 어댑터
  경계(`app.common.error.error_handler`) 한 곳의 몫이다(Exception 부품 §7).

  이 파일에 `raise AppException`이 하나도 없다는 사실 자체가 계약이다. 판정이 여기 남으면
  도메인 파일만 읽어선 규칙을 알 수 없게 되고, 같은 규칙이 어댑터마다 복제된다 — 실제로
  "한 회원 = 활성 매장 1곳"이 그렇게 11곳까지 번졌다(20260728_0001).
"""

from uuid import UUID

from sqlalchemy import insert, literal, select
from sqlalchemy.orm import aliased

from app.core.adapters.outbound.persistence.member_clauses import usable_member
from app.core.adapters.outbound.persistence.orm.member import MemberRow, MembershipRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.domain.models.member.member import is_usable_state
from app.core.domain.models.member.membership import Membership
from app.core.domain.services.member import membership_rules_service
from app.core.ports.contracts.member import (
    DashboardMembership,
)

# 멤버십 조회 경로(fetch_memberships·fetch_memberships_for_members·fetch_membership)가
# 공유하는 projection 컬럼 목록(SELECT 목록과 매퍼가 갈리지 않도록 한곳에서 정의). 순서·키는
# 옛 raw SQL과 1:1이고, `.mappings()` 키는 store_name/store_status 라벨을 제외하면 컬럼명 그대로다.
_MEMBERSHIP_COLUMNS = (
    MembershipRow.id,
    MembershipRow.member_id,
    MembershipRow.store_id,
    StoreRow.name.label("store_name"),
    StoreRow.status.label("store_status"),
    MembershipRow.store_role,
    MembershipRow.status,
    MembershipRow.created_at,
    MembershipRow.updated_at,
)


def _membership_from_row(row) -> DashboardMembership:
    return DashboardMembership(
        id=row["id"],
        member_id=row["member_id"],
        store_id=row["store_id"],
        store_name=row["store_name"],
        store_status=row["store_status"],
        store_role=row["store_role"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def fetch_memberships(session, member_id: UUID) -> list[DashboardMembership]:
    rows = (
        session.execute(
            select(*_MEMBERSHIP_COLUMNS)
            .join(StoreRow, StoreRow.id == MembershipRow.store_id)
            .where(MembershipRow.member_id == member_id)
            .order_by(
                MembershipRow.status.asc(),
                MembershipRow.created_at.desc(),
                MembershipRow.id.desc(),
            )
        )
        .mappings()
        .all()
    )
    return [_membership_from_row(row) for row in rows]


def fetch_memberships_for_members(
    session,
    member_ids: list[UUID],
) -> dict[UUID, list[DashboardMembership]]:
    if not member_ids:
        return {}
    # 목록 조회의 N+1 방지용 배치 로더: in_(member_ids)로 한 방에 긁어 member_id별로 그룹핑.
    rows = (
        session.execute(
            select(*_MEMBERSHIP_COLUMNS)
            .join(StoreRow, StoreRow.id == MembershipRow.store_id)
            .where(MembershipRow.member_id.in_(member_ids))
            .order_by(
                MembershipRow.member_id.asc(),
                MembershipRow.status.asc(),
                MembershipRow.created_at.desc(),
                MembershipRow.id.desc(),
            )
        )
        .mappings()
        .all()
    )
    grouped: dict[UUID, list[DashboardMembership]] = {member_id: [] for member_id in member_ids}
    for row in rows:
        grouped.setdefault(row["member_id"], []).append(_membership_from_row(row))
    return grouped


def fetch_membership(session, membership_id: UUID) -> DashboardMembership | None:
    row = (
        session.execute(
            select(*_MEMBERSHIP_COLUMNS)
            .join(StoreRow, StoreRow.id == MembershipRow.store_id)
            .where(MembershipRow.id == membership_id)
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    return _membership_from_row(row)


def _fetch_has_last_owner_conflict(session, member_id: UUID) -> bool:
    # 이 회원이 어느 매장에서든 '마지막 남은 활성 owner'인지 조회(정지/강등 판정용 사실만 반환).
    # not exists 서브쿼리로 '이 회원 외에 살아있는 active owner가 하나도 없는' 매장이 있는지 탐지.
    # aliased()로 memberships를 owner_membership(바깥)·remaining_owner(안)로 두 번 참조한다.
    owner_membership = aliased(MembershipRow, name="owner_membership")
    remaining_owner = aliased(MembershipRow, name="remaining_owner")
    remaining_member = aliased(MemberRow, name="remaining_member")
    remaining = (
        select(literal(1))
        .select_from(remaining_owner)
        .join(remaining_member, remaining_member.id == remaining_owner.member_id)
        .where(
            remaining_owner.store_id == owner_membership.store_id,
            remaining_owner.member_id != member_id,
            remaining_owner.store_role == "owner",
            remaining_owner.status == "active",
            usable_member(remaining_member),
        )
    )
    row = session.execute(
        select(owner_membership.store_id)
        .where(
            owner_membership.member_id == member_id,
            owner_membership.store_role == "owner",
            owner_membership.status == "active",
            ~remaining.exists(),
        )
        .limit(1)
    ).first()
    return row is not None


def ensure_member_not_last_owner(session, member_id: UUID) -> None:
    """이 회원을 정지/강등해도 매장에 owner가 남는지 조회하고, 마지막 owner면 판정을 위임한다.

    조회(이 함수)와 판정(`membership_rules_service.ensure_not_last_owner`)을 가른다 — 판정
    자체("남은 owner가 0명이면 금지")는 DB 기술과 무관한 사실이라 도메인 서비스가 지고, 이
    함수는 그 사실을 세는 SQL만 진다.

    Args:
        session: write_tx()가 연 트랜잭션 내 SQLAlchemy Session.
        member_id: 정지/강등 대상 회원.
    Raises:
        AppException: 이 회원이 어느 매장에서든 마지막 남은 active owner면
            MemberErrorCode.DASHBOARD_LAST_OWNER_FORBIDDEN(409).
    """
    conflict = _fetch_has_last_owner_conflict(session, member_id)
    membership_rules_service.ensure_not_last_owner(has_no_remaining_active_owner=conflict)


def _fetch_member_connectable(session, member_id: UUID) -> bool:
    # for update로 잠가 검사~쓰기 사이의 상태 변화를 방지. 판정에 필요한 사실(연결 가능한지)만 반환.
    member = (
        session.execute(
            select(MemberRow.status, MemberRow.withdrawn_at)
            .where(MemberRow.id == member_id)
            .with_for_update()
        )
        .mappings()
        .first()
    )
    return member is not None and is_usable_state(member["status"], member["withdrawn_at"])


def _fetch_store_status_for_connect(session, store_id: UUID) -> str | None:
    store = (
        session.execute(select(StoreRow.status).where(StoreRow.id == store_id).with_for_update())
        .mappings()
        .first()
    )
    return store["status"] if store is not None else None


def ensure_member_and_store_connectable(
    session,
    *,
    member_id: UUID,
    store_id: UUID,
) -> None:
    """소속 부여/재활성화의 선행조건(회원 active&미탈퇴, 매장 존재&운영 상태)을 조회하고 판정한다.

    회원 쪽을 먼저 조회·판정해 실패하면 매장 행을 조회(및 `FOR UPDATE` 잠금)하지 않고 바로
    끝낸다 — 원래 SQL 헬퍼의 짧은 회로를 그대로 보존한다.

    Args:
        session: write_tx()가 연 트랜잭션 내 SQLAlchemy Session.
        member_id: 연결하려는 회원.
        store_id: 연결하려는 매장.
    Raises:
        AppException: 회원이 없거나 active·미탈퇴 상태가 아니면
            MemberErrorCode.DASHBOARD_USER_NOT_FOUND(404). 매장이 없으면
            StoreErrorCode.STORE_NOT_FOUND(404). 매장이 있어도 ACTIVE/ONBOARDING이 아닌
            비운영 상태면 MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT(409).
    """
    member_connectable = _fetch_member_connectable(session, member_id)
    membership_rules_service.ensure_member_connectable(member_connectable=member_connectable)
    store_status = _fetch_store_status_for_connect(session, store_id)
    membership_rules_service.ensure_store_connectable(store_status=store_status)


def lock_member_store_membership(session, member_id: UUID, store_id: UUID):
    """`(member_id, store_id)` 행을 잠그고 **행 전체**를 돌려준다.

    전에는 컬럼 다섯 개만 읽었다. 엔티티를 세우려면 전 필드가 필요하고, 같은 행·같은 락이라
    페이지를 한 번 더 읽지 않으므로 컬럼 몇 개를 더 읽는 값은 사실상 없다.
    """
    return (
        session.execute(
            select(MembershipRow)
            .where(
                MembershipRow.member_id == member_id,
                MembershipRow.store_id == store_id,
            )
            .with_for_update()
        )
        .scalars()
        .one_or_none()
    )


def restore_membership(row) -> Membership:
    """잠근 행 → 소속 엔티티. **저장값 그대로** 옮긴다.

    표시 판정도 관용 강하도 없다 — U 슬롯이 이 엔티티를 통짜로 되쓰므로 여기서 값을 손보면
    읽기 전용 관용이 그대로 쓰기 파괴가 된다.
    """
    return Membership.model_validate(row, from_attributes=True)


def insert_membership(session, membership: Membership) -> None:
    """소속 엔티티를 새 행으로 넣는다 — 초대 소비 경로의 `memberships` INSERT.

    ⚠️ "유일한 INSERT"는 아니다. `memberships` 에 INSERT 하는 자리는 세는 명령으로 본다:

        grep -rnE "insert into memberships|(pg_)?insert\\((memberships_t|memberships|MembershipRow)\\)" \\
             app/ scripts/ --include=*.py --include=*.sh

    그 출력의 줄마다 범주가 다르고, 범주별로 뜻이 다르다:
        운영       이 함수 (`membership_helpers.insert_membership`) — 원자
                   `StoreInvitationRepository.redeem` 이 부른다. 그리고 정본 C
                   `PostgresMembershipRepository.create` — 대시보드 부여 경로가 탄다
                   (2026-08-02 에 갈렸다. 그 전에는 걷힌 원자 `grant`·`transfer_owner` 도
                   이 함수를 불러 운영 범주가 이 자리 뿐이었다).
        dev 전용   `dev_seed.ensure_dev_membership_context` — 엔티티를 안 거치고
                   `pg_insert(memberships_t)` 로 raw upsert 한다. container 가 무조건
                   배선하므로(`container.py` 의 `dev_seed_fn=`) "안 쓰는 코드"가 아니다.
        비-Python  없다 — `scripts/seed-live.sh` 는 `members` 만 넣는다(위 명령이 센다).
    이 함수가 지는 것은 **어휘·컬럼 규율**이다(엔티티를 받는다, 시각은 DB 시계). 운영
    범주가 갈린 뒤에도 그 규율은 양쪽이 같고, 각각 다른 래칫이 잰다 — 이쪽은
    `_ATOMIC_CREATE_SLOTS`, `create` 쪽은 `_CANON_CRUD_ADAPTERS` 의 C 칸이다.

    `created_at`/`updated_at` 을 **일부러 안 넣는다** → `server_default now()`(DB 시계).
    엔티티는 두 값을 들고 오지만 저장을 지시하지 않는다(`WorkOrder.schedule` 과 같은 자리).
    이 컬럼들이 소비되는 곳이 `fetch_memberships` 의 정렬(`status asc, created_at desc,
    id desc`)과 wire 응답이고, 같은 컬럼을 U 슬롯이 `func.now()` 로 찍고 있어 여기만 앱
    시계로 옮기면 **한 컬럼이 두 시계로 갈린다**(clock 규약 §6 판정 (c)).

    드리프트 래칫: `tests/unit/test_orm_conventions.py` 의 `_ATOMIC_CREATE_SLOTS`.
    """
    session.execute(
        insert(MembershipRow).values(
            id=membership.id,
            member_id=membership.member_id,
            store_id=membership.store_id,
            store_role=membership.store_role.value,
            status=membership.status.value,
        )
    )
