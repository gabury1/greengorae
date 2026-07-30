"""AuthQueries 포트의 Postgres 구현 어댑터."""

from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.auth_membership_context import (
    _context,
    _membership_context_select,
)
from app.core.domain.models.auth.read_models import AuthMembershipContext
from app.core.ports.queries.auth_queries import AuthQueries


class PostgresAuthQueries(AuthQueries):
    """활성 멤버십 컨텍스트(members+stores+memberships 조인 read) 조회 구현.

    정본 저장소(`PostgresAuthRepository`)와 같은 `sessionmaker`를 받는다. 저장소가
    추가로 받는 `dev_seed_fn`은 dev 시드 경로(`ensure_dev_membership_context`, 정본
    포트 소유) 전용이라 여기로 넘기지 않는다 — 조회 쪽에서 쓰이지 않는 죽은 인자다.

    전부 읽기 메서드라 `write_tx()`를 쓰지 않는다 — `session_factory()`를 직접 열어
    커밋 없이 `with` 종료 시 Session.close()의 암묵적 rollback으로 닫힌다(정본 쪽
    "메서드 하나 = Session 하나" 경계 그대로).

    조인 SELECT(`_membership_context_select`)와 행→값객체 매퍼(`_context`)는
    `auth_membership_context`(접두사 없는 공유 모듈)에 있다 — 정본 구현과 조회 구현은
    파일 단위 독립성 계약 때문에 서로를 import 할 수 없어서다. `_and_store_id` 변형은
    특정 매장으로 좁힌다.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
    ):
        self.session_factory = session_factory

    def find_active_membership_context_by_member_id(
        self,
        member_id: UUID,
    ) -> AuthMembershipContext | None:
        with self.session_factory() as session:
            row = session.execute(_membership_context_select(member_id)).first()
        return _context(row) if row else None

    def find_active_membership_context_by_member_id_and_store_id(
        self,
        member_id: UUID,
        store_id: UUID,
    ) -> AuthMembershipContext | None:
        with self.session_factory() as session:
            row = session.execute(_membership_context_select(member_id, store_id)).first()
        return _context(row) if row else None
