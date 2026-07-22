"""StoreRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import literal, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.store import Store as _StoreEntity
from app.core.ports.repositories.store_repository import StoreRepository


class PostgresStoreRepository(StoreRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(device 저장소와 동형).

    메서드 하나 = `Session` 하나. 읽기 전용이라 커밋 없이 `with` 종료 시
    Session.close()의 암묵적 rollback으로 닫힌다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def store_exists(self, store_id: UUID) -> bool:
        # 엔티티 컬럼 대신 literal(1)을 select — 존재 판정에 행 내용이 필요 없다.
        stores = _StoreEntity.__table__
        with self.session_factory() as session:
            row = session.execute(
                select(literal(1)).select_from(stores).where(stores.c.id == store_id).limit(1)
            ).first()
        return row is not None
