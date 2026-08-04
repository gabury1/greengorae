"""adapters/outbound · PostgresRepository — `MembershipQueries` 의 Postgres 구현.

매장을 조인한 소속 투영 둘만 진다. 쓰기는 없다 — 소속 정본은
`postgres_membership_repository.py` 소관이고 그쪽과는 파일 단위로 남남이다(import-linter
독립성 계약). 회원 목록 투영은 `postgres_member_queries.py` 로 갈라졌다.

소속 SQL 자체는 `membership_helpers` 공유 모듈이 든다 — 정본 저장소도 쓰기 뒤 같은 모양을
읽어야 해서, 그 질의는 실제로 두 갈래가 공유한다(회원 컬럼 매퍼와 다른 점이다).

읽기뿐이라 `write_tx()` 를 쓰지 않는다 — `session_factory()` 를 직접 열어 커밋 없이 `with`
종료 시 `Session.close()` 의 암묵 rollback 으로 닫는다.
"""

from uuid import UUID

from sqlalchemy import literal, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence import membership_helpers
from app.core.adapters.outbound.persistence.orm.member import MemberRow
from app.core.ports.contracts.member import DashboardMembership
from app.core.ports.queries.membership_queries import MembershipQueries


class PostgresMembershipQueries(MembershipQueries):
    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def list_memberships(self, member_id: UUID) -> list[DashboardMembership] | None:
        with self.session_factory() as session:
            # 회원 부재와 "소속 없음(빈 리스트)"을 구분하기 위해 존재 여부를 먼저 확인(None vs []).
            if self._member_exists(session, member_id) is False:
                return None
            return membership_helpers.fetch_memberships(session, member_id)

    def find_membership(self, membership_id: UUID) -> DashboardMembership | None:
        with self.session_factory() as session:
            return membership_helpers.fetch_membership(session, membership_id)

    @staticmethod
    def _member_exists(session, member_id: UUID) -> bool:
        return session.execute(select(literal(1)).where(MemberRow.id == member_id)).first() is not None
