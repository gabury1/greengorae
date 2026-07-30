"""FeedbackRepository 포트의 Postgres 구현 어댑터.

최근 이벤트 원천 조회 투영(`list_mobile_recent_event_sources`)은 여기 없다 —
postgres_feedback_queries.py 소관이며 그쪽과는 파일 단위로 남남이다(import-linter
독립성 계약).
"""

from __future__ import annotations

from sqlalchemy import insert
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.core.adapters.outbound.persistence.orm.feedback import ComfortFeedbackRow
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models import ComfortFeedback
from app.core.ports.repositories.feedback_repository import FeedbackRepository


class PostgresFeedbackRepository(FeedbackRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(store 저장소와 동형).

    메서드 하나 = `Session` 하나. 쓰기 메서드는 `write_tx()`(persistence/write_tx.py)로
    열어 정상 종료 시 커밋한다 — 조회 투영이 갈라져 나가면서 읽기 메서드는 남지 않았다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def create_comfort_feedback(
        self,
        store_id: str,
        member_id: str,
        feedback_type: str,
    ) -> ComfortFeedback:
        feedback_id = uuid7()
        feedback = ComfortFeedbackRow.__table__
        with write_tx(self.session_factory) as session:
            row = (
                session.execute(
                    insert(feedback)
                    .values(
                        id=feedback_id,
                        store_id=store_id,
                        member_id=member_id,
                        feedback_type=feedback_type,
                    )
                    .returning(
                        feedback.c.id,
                        feedback.c.store_id,
                        feedback.c.member_id,
                        feedback.c.feedback_type,
                        feedback.c.created_at,
                    )
                )
                .mappings()
                .one()
            )

        return ComfortFeedback(
            id=row["id"],
            store_id=row["store_id"],
            member_id=row["member_id"],
            feedback_type=row["feedback_type"],
            created_at=row["created_at"],
        )
