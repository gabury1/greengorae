"""adapters/outbound · PostgresRepository — `MembershipQueries` 의 Postgres 구현."""

from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.support import membership_helpers
from app.core.ports.contracts.membership import MembershipView
from app.core.ports.queries.membership_queries import MembershipQueries


class PostgresMembershipQueries(MembershipQueries):
    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def list_memberships(self, member_id: UUID) -> list[MembershipView]:
        with self.session_factory() as session:
            return membership_helpers.fetch_memberships(session, member_id)

    def find_membership(self, membership_id: UUID) -> MembershipView | None:
        with self.session_factory() as session:
            return membership_helpers.fetch_membership(session, membership_id)
