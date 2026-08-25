"""Postgres 어댑터 공유 헬퍼 — 멤버십 조회와 "마지막 owner"·"연결 가능" 보증.

여러 어댑터가 **같은 트랜잭션(session) 안에서** 쓰는 멤버십 조회/방어 로직을 한곳에 둔다.
과거엔 회원 저장소가 멤버십 저장소의 private 메서드를
`self._memberships._fetch_memberships(...)` 처럼 직접 호출해 두 저장소가 서로를 알았다 —
그 결합을 끊기 위해 `row_converters.py` 와 같은 선례를 따라 이 모듈로 끌어올렸다.
점유자 명부는 여기 안 적는다(산문 명부는 낡아도 아무도 안 잡는다) — 누가 쓰는지 재는 명령은
이 docstring 끝에 있다.

**이 파일은 `memberships` 에 쓰지 않는다.** 남은 것은 조회(및 `FOR UPDATE` 락)와 판정
위임뿐이다. `memberships` 로 가는 INSERT 의 범주별 목록과 세는 명령은
`PostgresMembershipRepository.create` docstring 에 있다.

NOTE **걷은 것을 되살리지 마라.** `insert_membership` 은 정본 C 와 달리 저장 시점 게이트
(`ensure_member_and_store_connectable`)를 안 태웠다 — 다시 배선하면 그 게이트를 우회하는
두 번째 생성 경로가 열린다. 소속을 만들어야 하면 `PostgresMembershipRepository.create` 를,
잠그고 고쳐야 하면 같은 파일의 정본 U 를 불러라(락·복원·불변식·통짜 UPDATE 가 그 안에 있다).

- 클래스 상태에 기대지 않는다 — 전부 `session`(SQLAlchemy `Session`)을 인자로 받는 모듈 함수다.
  호출자가 자기가 연 `Session`을 그대로 넘긴다(쓰기 경로는 `write_tx()`, 조회 구현은 자기
  세션) — Connection이 아니라 Session이 실제 계약이다. Core
  `select()`/`update()` 표현식은 `Session.execute()`에서도 `Connection.execute()`와
  동일하게 동작해 이 함수들을 그대로 재사용할 수 있다.
- SQL·트랜잭션 사용 방식은 바뀌지 않았다(같은 쿼리, 같은 순서, 같은 락).
- **이 파일은 판정하지 않는다.** 조회(및 `FOR UPDATE` 락)와 저장만 지고, "마지막
  owner"·"연결 가능"·"역할 멱등"처럼 조회 결과로 결정되는 규칙은 전부
  `MembershipRulesService`에 위임한다 — 그 판정들이 조회 결과를 bool/str 인자로만 받고
  실패 시 `AppException`을 던진다. 그 서비스는 **호출자가 인자로 넘긴다**: 이 모듈에는
  상태가 없고, 인스턴스를 쥐는 것은 이 함수들을 부르는 어댑터다. HTTP로의 번역은 어댑터
  경계(`app.common.error.error_handler`) 한 곳의 몫이다(Exception 부품 §7).

  이 파일에 `raise AppException`이 하나도 없다는 사실 자체가 계약이다. 판정이 여기 남으면
  도메인 파일만 읽어선 규칙을 알 수 없게 되고, 같은 규칙이 어댑터마다 복제된다 — 실제로
  "한 회원 = 활성 매장 1곳"이 그렇게 11곳까지 번졌다(20260728_0001).

이 모듈을 누가 쓰는지 재는 명령:

    grep -rn "import membership_helpers" app/ --include=*.py
"""

from uuid import UUID

from sqlalchemy import literal, select
from sqlalchemy.orm import aliased

from app.common.error import AppException, MembershipErrorCode, StoreErrorCode
from app.core.adapters.outbound.persistence.support.member_clauses import usable_member
from app.core.adapters.outbound.persistence.orm.member import MemberRow, MembershipRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.domain.models.member.member import is_usable_state
from app.core.domain.services.membership.membership_rules_service import MembershipRulesService
from app.core.domain.models.member.enums.membership_status import MembershipStatus
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.ports.contracts.membership import MembershipView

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


def _membership_from_row(row) -> MembershipView:
    """행 → 소속 투영. 어휘는 **경계에서 enum 으로 좁힌다.**

    `MembershipView` 는 frozen dataclass 라 런타임 검증이 없다 — 원시 문자열을 그대로 담으면
    타입은 `StoreRole` 이라고 말하는데 실제로는 `str` 이 그대로 들어간다. 여기서 좁혀야 저장된
    어휘가 도메인 어휘와 갈릴 때 그 자리에서 터진다(DB CHECK 가 같은 값들을 강제하므로
    정상 행은 전부 통과한다).
    """
    return MembershipView(
        id=row["id"],
        member_id=row["member_id"],
        store_id=row["store_id"],
        store_name=row["store_name"],
        store_status=row["store_status"],
        store_role=StoreRole(row["store_role"]),
        status=MembershipStatus(row["status"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def fetch_memberships(session, member_id: UUID) -> list[MembershipView]:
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
) -> dict[UUID, list[MembershipView]]:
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
    grouped: dict[UUID, list[MembershipView]] = {member_id: [] for member_id in member_ids}
    for row in rows:
        grouped.setdefault(row["member_id"], []).append(_membership_from_row(row))
    return grouped


def fetch_membership(session, membership_id: UUID) -> MembershipView | None:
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


def ensure_member_not_last_owner(
    session,
    member_id: UUID,
    membership_rules_service: MembershipRulesService,
) -> None:
    """이 회원을 정지/강등해도 매장에 owner가 남는지 조회하고, 마지막 owner면 판정을 위임한다.

    조회(이 함수)와 판정(`MembershipRulesService.ensure_not_last_owner`)을 가른다 — 판정
    자체("남은 owner가 0명이면 금지")는 DB 기술과 무관한 사실이라 도메인 서비스가 지고, 이
    함수는 그 사실을 세는 SQL만 진다.

    Args:
        session: write_tx()가 연 트랜잭션 내 SQLAlchemy Session.
        member_id: 정지/강등 대상 회원.
        membership_rules_service: 판정의 정본. 부르는 어댑터가 생성자로 받은 것을 그대로 넘긴다.
    Raises:
        AppException: 이 회원이 어느 매장에서든 마지막 남은 active owner면
            MembershipErrorCode.LAST_OWNER_FORBIDDEN(409).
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


def _fetch_store_status_for_connect(session, store_id: UUID) -> StoreStatus | None:
    """저장 시점 게이트가 볼 매장 상태를 잠근 채 읽어 **도메인 어휘로 올려** 돌려준다.

    Row 를 도메인 어휘로 번역하는 것이 어댑터 책임이라 여기서 `StoreStatus` 로 올린다 —
    판정하는 쪽이 `("ACTIVE", "ONBOARDING")` 을 손으로 다시 적지 않게 하는 것이 목적이다.
    `ck_stores_status` CHECK 가 초기 스키마(`20260606_0001_mvp_schema`)부터
    `StoreStatus` 어휘 넷과 정확히 같아, 이 승격은 `ValueError` 를 낼 수 없다.

    컬럼 하나만 읽는 이유: 이 판정은 **저장 시점 불변식**이라 쓰기와 같은 트랜잭션·같은
    락 안이어야 하고, 매장을 엔티티로 재구성하면 깨진 `schedule` JSONB 라는 새 실패
    모드를 물려받는다(`StoreQueries.exists` docstring 이 이름으로 거절한 방향).
    """
    store = (
        session.execute(select(StoreRow.status).where(StoreRow.id == store_id).with_for_update())
        .mappings()
        .first()
    )
    return StoreStatus(store["status"]) if store is not None else None


def ensure_member_and_store_connectable(
    session,
    *,
    member_id: UUID,
    store_id: UUID,
    membership_rules_service: MembershipRulesService,
) -> None:
    """소속 부여/재활성화의 선행조건(회원 active&미탈퇴, 매장 존재&운영 상태)을 조회하고 판정한다.

    회원 쪽을 먼저 조회·판정해 실패하면 매장 행을 조회(및 `FOR UPDATE` 잠금)하지 않고 바로
    끝낸다 — 원래 SQL 헬퍼의 짧은 회로를 그대로 보존한다.

    Args:
        session: write_tx()가 연 트랜잭션 내 SQLAlchemy Session.
        member_id: 연결하려는 회원.
        store_id: 연결하려는 매장.
        membership_rules_service: 회원 쪽 판정의 정본. 부르는 어댑터가 그대로 넘긴다.
    Raises:
        AppException: 회원이 없거나 active·미탈퇴 상태가 아니면
            MemberErrorCode.MEMBER_NOT_FOUND(404). 매장이 없으면
            StoreErrorCode.STORE_NOT_FOUND(404). 매장이 있어도 ACTIVE/ONBOARDING이 아닌
            비운영 상태면 MembershipErrorCode.MEMBERSHIP_CONFLICT(409).
    """
    member_connectable = _fetch_member_connectable(session, member_id)
    membership_rules_service.ensure_member_connectable(member_connectable=member_connectable)
    # 매장 쪽은 조건(`StoreStatus.is_connectable`)을 묻고 이 경로의 코드를 실을 뿐이라
    # 여기서 편다 — 순서가 계약이다(존재 → 상태).
    store_status = _fetch_store_status_for_connect(session, store_id)
    if store_status is None:
        raise AppException(StoreErrorCode.STORE_NOT_FOUND)
    if not store_status.is_connectable:
        raise AppException(MembershipErrorCode.MEMBERSHIP_CONFLICT)
