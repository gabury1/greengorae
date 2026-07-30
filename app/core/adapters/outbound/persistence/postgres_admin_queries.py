"""Postgres 구현 — 회원(member) 목록 조회 어댑터.

AdminQueries 포트(`app.core.ports.queries.admin_queries`)의 구현체. 정본 저장소
(`PostgresAdminMemberRepository`)에서 파일 단위로 갈라져 나왔다 — 조인 + 집계 +
페이지네이션 투영인 `list_members` 하나만 여기 산다.

정본 저장소와 같은 container 소유 `sessionmaker`를 받는다(그쪽이 받는 인자가 그것
하나뿐이라 넘길 다른 주입 설정도 없다). 읽기 메서드뿐이라 `write_tx()`를 쓰지 않는다 —
`session_factory()`를 직접 열어 커밋 없이 `with` 종료 시 Session.close()의 암묵적
rollback으로 닫힌다(정본 쪽 "메서드 하나 = Session 하나" 경계 그대로).

회원 projection 컬럼 목록(`_USER_COLUMNS`)과 행→투영 매퍼(`_member_from_row`)는
`member_row_converters`(접두사 없는 공유 모듈)에 있다 — 정본 구현과 조회 구현은 파일
단위 독립성 계약 때문에 서로를 import 할 수 없어서다. 소속 배치 조회는 기존대로
`membership_helpers` 공유 모듈을 쓴다(멤버십 SQL을 복제하지 않는다).
"""

from uuid import UUID

from sqlalchemy import func, literal, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence import membership_helpers
from app.core.adapters.outbound.persistence.member_row_converters import (
    _USER_COLUMNS,
    _member_from_row,
)
from app.core.adapters.outbound.persistence.orm.member import MemberRow, MembershipRow
from app.core.ports.contracts.member import (
    DashboardMemberStatus,
    DashboardMemberList,
)
from app.core.ports.queries.admin_queries import AdminQueries


class PostgresAdminQueries(AdminQueries):
    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def list_members(
        self,
        *,
        query: str | None = None,
        status: DashboardMemberStatus | None = None,
        store_id: UUID | None = None,
        limit: int = 50,
    ) -> DashboardMemberList:
        conditions = self._list_filters(query=query, status=status, store_id=store_id)
        with self.session_factory() as session:
            total = session.execute(
                select(func.count()).select_from(MemberRow).where(*conditions)
            ).scalar_one()
            rows = (
                session.execute(
                    select(*_USER_COLUMNS)
                    .where(*conditions)
                    .order_by(MemberRow.created_at.desc(), MemberRow.id.desc())
                    .limit(limit)
                )
                .mappings()
                .all()
            )
            # N+1 회피: 페이지의 회원 id를 한 번에 모아 소속을 배치 조회한 뒤 매핑.
            memberships = membership_helpers.fetch_memberships_for_members(
                session, [row["id"] for row in rows]
            )
            items = [_member_from_row(row, memberships.get(row["id"], [])) for row in rows]
        return DashboardMemberList(items=items, total=int(total))

    def _list_filters(
        self,
        *,
        query: str | None,
        status: DashboardMemberStatus | None,
        store_id: UUID | None,
    ) -> list:
        # 동적 WHERE 조립: 조건 리스트를 select().where(*conditions)로 넘긴다(빈 리스트면 WHERE 없음).
        # 값은 전부 바인딩 파라미터로 들어가므로 인젝션은 아니다.
        conditions: list = []
        if query:
            pattern = f"%{query.strip().lower()}%"
            conditions.append(
                or_(
                    func.lower(func.coalesce(MemberRow.email, "")).like(pattern),
                    func.lower(MemberRow.name).like(pattern),
                    func.lower(func.coalesce(MemberRow.phone, "")).like(pattern),
                )
            )
        if status:
            conditions.append(MemberRow.status == status)
        if store_id:
            # 매장 필터는 '그 매장에 active 소속이 존재'로 해석(EXISTS, m.id로 상관).
            conditions.append(
                select(literal(1))
                .where(
                    MembershipRow.member_id == MemberRow.id,
                    MembershipRow.store_id == store_id,
                    MembershipRow.status == "active",
                )
                .exists()
            )
        return conditions
