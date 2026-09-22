"""adapters/outbound · PostgresRepository — `MemberQueries` 의 Postgres 구현."""

from uuid import UUID

from sqlalchemy import func, literal, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.support import membership_helpers
from app.core.adapters.outbound.persistence.orm.member import MemberRow, MembershipRow
from app.core.domain.models.member.member import Member, MemberStatus
from app.core.ports.contracts.member import MemberListView, MemberView
from app.core.ports.queries.member_queries import MemberQueries

# 회원 projection 컬럼 목록. 순서·키는 옛 raw SQL 과 1:1 이고, `.mappings()` 키는 컬럼명 그대로다.
_MEMBER_COLUMNS = (
    MemberRow.id,
    MemberRow.email,
    MemberRow.name,
    MemberRow.phone,
    MemberRow.oauth_provider,
    MemberRow.oauth_subject,
    MemberRow.is_platform_admin,
    MemberRow.status,
    MemberRow.withdrawn_at,
    MemberRow.created_at,
    MemberRow.updated_at,
)


class PostgresMemberQueries(MemberQueries):
    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def list_members(
        self,
        *,
        query: str | None = None,
        phone_query: str | None = None,
        status: MemberStatus | None = None,
        store_id: UUID | None = None,
        limit: int = 50,
    ) -> MemberListView:
        conditions = self._list_filters(
            query=query, phone_query=phone_query, status=status, store_id=store_id
        )
        with self.session_factory() as session:
            total = session.execute(
                select(func.count()).select_from(MemberRow).where(*conditions)
            ).scalar_one()
            rows = (
                session.execute(
                    select(*_MEMBER_COLUMNS)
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
            # 행 → 엔티티. 읽기도 도메인을 거치는 이유는 값 규칙이 응답에 걸리게 하기
            # 위해서다 — 그러지 않으면 저장된 전화번호가 `010-1234-5678` 과
            # `01012345678` 로 갈린 채 나가 목록 검색이 그 값을 못 찾는다.
            #
            # **화면 모양으로 옮기지는 않는다.** 여기가 만드는 것은 View 고, 무엇을 실어
            # 보낼지는 응용의 Result 가 정한다(`MemberDetailResult.of`).
            items = [
                MemberView(
                    member=Member.model_validate(row, from_attributes=True),
                    memberships=memberships.get(row["id"], []),
                )
                for row in rows
            ]
        return MemberListView(items=items, total=int(total))

    def _list_filters(
        self,
        *,
        query: str | None,
        phone_query: str | None,
        status: MemberStatus | None,
        store_id: UUID | None,
    ) -> list:
        # 동적 WHERE 조립: 조건 리스트를 select().where(*conditions)로 넘긴다(빈 리스트면 WHERE 없음).
        # 값은 전부 바인딩 파라미터로 들어가므로 인젝션은 아니다.
        conditions: list = []
        if query:
            pattern = f"%{query.strip().lower()}%"
            terms = [
                func.lower(func.coalesce(MemberRow.email, "")).like(pattern),
                func.lower(MemberRow.name).like(pattern),
                func.lower(func.coalesce(MemberRow.phone, "")).like(pattern),
            ]
            # 응용이 값객체로 접어 준 표기. 사용자가 `010-5555-1996` 처럼 쳐도 저장 표기
            # (숫자만)와 맞는다. 정규화 규칙을 여기 다시 적지 않는 이유는 그 소유자가
            # `Phone` 하나여야 하기 때문이다.
            if phone_query:
                terms.append(func.coalesce(MemberRow.phone, "").like(f"%{phone_query}%"))
            conditions.append(or_(*terms))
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
