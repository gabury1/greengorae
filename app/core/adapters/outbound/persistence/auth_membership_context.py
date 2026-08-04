"""auth 어댑터 여러 갈래가 함께 쓰는 활성 멤버십 컨텍스트 SELECT와 행→값객체 매퍼.

원래 `postgres_auth_repository.py`의 모듈 함수(`_membership_context_select`)와
저장소 staticmethod(`PostgresAuthRepository._context`)였다. 조회 구현
(`postgres_auth_queries.py`)이 정본 저장소에서 파일 단위로 갈라지면서 서로를 import 할
수 없게 됐다 — import-linter 독립성 계약이 파일 단위라, 한쪽이 다른 쪽의 private 헬퍼를
부르면 그 계약이 무의미해진다. 그래서 두 헬퍼를 여기로 끌어올린다 —
`row_converters.py`·`membership_helpers.py`·`device_row_converters.py`와 같은 선례다.
`postgres_` 접두사가 없는 파일이라 래칫·독립성 계약 어디에도 걸리지 않는다.

지금 이 둘을 쓰는 쪽은 조회 구현(`postgres_auth_queries.py`)과 dev 전용 시드
(`dev_seed.py`)다. dev 시드는 seed 후 컨텍스트를 확인하는 SELECT/매퍼로 이것을 재사용한다
(전에는 저장소 모듈에서 직접 가져갔다 — 가져오는 자리만 바뀌고 쓰는 내용은 같다).

SQL·주석은 옮기기 전 그대로다(질의 표현·필터 근거·판정 이력 보존).
"""

from uuid import UUID

from sqlalchemy import select

from app.core.adapters.outbound.persistence.member_clauses import usable_member
from app.core.adapters.outbound.persistence.orm.member import (
    MemberRow,
    MembershipRow,
)
from app.core.adapters.outbound.persistence.orm.store import (
    StoreRow,
)
from app.core.domain.models.member.enums.membership_status import MembershipStatus
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.member import MemberStatus, OauthProvider
from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.domain.models.auth.read_models import (
    AuthMember,
    AuthMembership,
    AuthMembershipContext,
    AuthStore,
)


def _membership_context_select(member_id: UUID, store_id: UUID | None = None):
    """활성 멤버십 컨텍스트 조인 read(members+stores+memberships)를 Core select로.

    `find_active_membership_context_by_member_id(_and_store_id)`와
    `ensure_dev_membership_context`의 컨텍스트 확인 SELECT가 공유한다 —
    구 raw SQL(`from memberships mship join members m ... join stores s ...`)과
    동일한 조인/필터를 표현식으로 낸다. 세 엔티티를 통째로 select 하므로
    컬럼 label(문자열)이 필요 없고, `_context()` 매퍼가 orm 객체 속성으로 읽어
    문자열 키 정합성 리스크가 없다.
    `store_id`가 주어지면 특정 매장으로 좁힌다(구 `_and_store_id` 변형).
    """
    # 세 엔티티를 통째로 select 한다(컬럼 label 대신). 각 엔티티가 자기 네임스페이스를
    # 가지므로 id/store_id 이름 충돌이 없고, _context() 매퍼가 orm 객체 속성(member.id 등)으로
    # 읽어 문자열 키(row["member_id"]) 정합성 리스크를 제거한다.
    #
    # D-auth 판정 — 두 필터를 분리해서 근거를 따로 적는다(이전엔 뭉뚱그려
    # "행 폭증"이라 썼는데, 그건 membership 쪽에만 성립하고 member 쪽엔 성립하지
    # 않는다 — 아래에서 정정).
    #
    # ① membership.status == "active" — 잔류(질의조건, 행 폭증 실제로 성립).
    # 이 WHERE는 이미 `MembershipRow.member_id == member_id`로 특정 회원 한 명에
    # 묶여 있지만, 한 회원의 멤버십 row 개수는 아무것도 제한하지 않는다 — archived(과거)
    # 이력이 쌓이는 데다, 20260728_0001에서 `uq_memberships_active_member_one_store`를
    # 철거해 **활성 멤버십도 여러 개일 수 있다**(다점포 점주·겸직).
    # 그래서 이 필터를 빼고 order_by 없는 limit(1)에 맡기면 어느 row(활성인지 archived인지)가
    # 뽑힐지 결정 불능이다 — 도메인에서 다시 고르려면 그 이력 전체를 끌어와야 한다.
    # 활성이 둘 이상일 때 "어느 매장 세션인가"는 아래 order_by 가 정한다 — **가장 먼저 소속된
    # 매장**이다(은수 결정, 2026-07-28). 처음 들어간 곳이 그 사람의 주 매장이고, 겸직으로 매장이
    # 하나 늘었다고 기존 사용자의 로그인 기본 화면이 옮겨가면 안 된다.
    # 전에는 order_by 자체가 없어 같은 회원이 로그인할 때마다 다른 매장을 받을 수 있었다.
    # "여러 매장 중 무엇을 기본으로 할지"를 사용자가 고르게 할지는 아직 미결이다. 그때는
    # store_id 를 명시해 부르는 쪽(`..._and_store_id`)이 이미 있으니 그쪽으로 흐르면 된다.
    #
    # ② member.status == "active" + withdrawn_at IS NULL — 잔류(응답 계약),
    # "행 폭증" 근거는 틀렸다. 이 select는 `MemberRow.id == MembershipRow.member_id`로
    # 조인되고 그 member_id는 함수 인자로 고정된 값이며 MemberRow.id는 PK다 —
    # 그래서 이 필터를 빼도 매칭되는 member row는 정확히 1개다(실측:
    # status='suspended' member 하나를 넣고 필터 없이 조회해도 count=1, 행 폭증
    # 없음). 이 필터의 진짜 효과는 "그 1행이 non-active/withdrawn이면 컨텍스트를
    # None으로 만드는 것"이고, 그 판정은 이미
    # `app/core/domain/services/auth_service.py`의 `ensure_member_allowed`
    # (`ensure_session_context_allowed`가 호출, `auth_service.py:50`)에 동일하게
    # 있다 — 즉 이 SQL 필터는 도메인 판정과 완전히 중복이고, 지금 도메인 쪽
    # 분기는 SQL이 먼저 걸러버려서 죽은 코드다. 그런데도 SQL에서 못 빼는 이유는
    # 행 폭증이 아니라 **응답 code가 바뀌기 때문**이다: 이 필터가 있으면
    # `_membership_context_select`가 None을 내고 `ensure_session_context_allowed`가
    # `AUTH_MEMBERSHIP_NOT_FOUND`를 던진다. 필터를 빼서 도메인 쪽
    # `ensure_member_allowed`가 대신 걸리게 하면 같은 케이스가
    # `AUTH_MEMBER_NOT_ALLOWED`(403)로 바뀐다(실측:
    # 스크립트로 두 경로를 직접 실행해 두 error_code.name을 확인함) —
    # `error_handler.py`가 `error_code.name`을 응답 code 문자열로 그대로 실어
    # API 계약이 된다. 이 중복을 걷어내려면 응답 변경을 감수해야 하므로 이 작업
    # 범위에서는 필터를 남긴다(은수 판단 대기 — 아래 보고 참고).
    stmt = (
        select(MemberRow, StoreRow, MembershipRow)
        .select_from(
            MembershipRow.__table__.join(MemberRow.__table__, MemberRow.id == MembershipRow.member_id).join(
                StoreRow, StoreRow.id == MembershipRow.store_id
            )
        )
        .where(
            MembershipRow.member_id == member_id,
            MembershipRow.status == "active",
            usable_member(MemberRow),
        )
        .order_by(MembershipRow.created_at.asc(), MembershipRow.id.asc())
        .limit(1)
    )
    if store_id is not None:
        stmt = stmt.where(MembershipRow.store_id == store_id)
    return stmt


def _context(row) -> AuthMembershipContext:
    # row = (MemberOrm, StoreOrm, MembershipOrm) 튜플. 각 orm 엔티티 속성으로 읽어
    # 포트 값객체로 변환한다 — 오타는 속성접근이라 타입체커/런타임이 즉시 잡는다.
    member_orm, store_orm, membership_orm = row
    return AuthMembershipContext(
        member=AuthMember(
            id=member_orm.id,
            email=member_orm.email,
            name=member_orm.name,
            oauth_provider=OauthProvider(member_orm.oauth_provider),
            status=MemberStatus(member_orm.status),
            withdrawn_at=member_orm.withdrawn_at,
        ),
        store=AuthStore(
            id=store_orm.id,
            name=store_orm.name,
            address=store_orm.address,
            status=StoreStatus(store_orm.status),
        ),
        membership=AuthMembership(
            id=membership_orm.id,
            member_id=membership_orm.member_id,
            store_id=membership_orm.store_id,
            store_role=StoreRole(membership_orm.store_role),
            status=MembershipStatus(membership_orm.status),
        ),
    )
