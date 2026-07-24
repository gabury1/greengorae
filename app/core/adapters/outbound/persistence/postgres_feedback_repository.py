"""FeedbackRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.core.domain.models import ComfortFeedback
from app.core.ports.read_models.store import RecentEventSourceView
from app.core.ports.repositories.feedback_repository import FeedbackRepository


class PostgresFeedbackRepository(FeedbackRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(store 저장소와 동형).

    메서드 하나 = `Session` 하나. 쓰기 메서드는 `session.commit()`으로 명시 커밋하고,
    읽기 메서드는 커밋 없이 `with` 종료 시 Session.close()의 암묵 rollback으로 닫힌다.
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
        with self.session_factory() as session:
            row = (
                session.execute(
                    text(
                        """
                    insert into comfort_feedback (
                        id, store_id, member_id, feedback_type
                    )
                    values (
                        :id, :store_id, :member_id, :feedback_type
                    )
                    returning
                        id,
                        store_id,
                        member_id,
                        feedback_type,
                        created_at
                    """
                    ),
                    {
                        "id": feedback_id,
                        "store_id": store_id,
                        "member_id": member_id,
                        "feedback_type": feedback_type,
                    },
                )
                .mappings()
                .one()
            )
            session.commit()

        return ComfortFeedback(
            id=row["id"],
            store_id=row["store_id"],
            member_id=row["member_id"],
            feedback_type=row["feedback_type"],
            created_at=row["created_at"],
        )

    def list_mobile_recent_event_sources(self, store_id: str) -> list[RecentEventSourceView]:
        with self.session_factory() as session:
            rows = (
                session.execute(
                    text(
                        """
                    select
                        'comfort_feedback' as source_type,
                        cf.id::text as source_id,
                        cf.created_at as created_at,
                        cf.feedback_type as feedback_type,
                        null::text as command_type,
                        null::text as command_status,
                        null::text as command_source,
                        null::text as decision_id,
                        '{}'::jsonb as payload,
                        null::text as location
                    from comfort_feedback cf
                    where cf.store_id = :store_id

                    union all

                    select
                        'device_commands' as source_type,
                        dc.id::text as source_id,
                        coalesce(dc.acked_at, dc.created_at) as created_at,
                        null::text as feedback_type,
                        dc.command_type as command_type,
                        dc.status as command_status,
                        dc.source as command_source,
                        dc.decision_id::text as decision_id,
                        dc.payload as payload,
                        coalesce(direct_aircon.install_location, direct_aircon.name, target_node.install_location, target_node.name) as location
                    from device_commands dc
                    left join aircons direct_aircon on direct_aircon.id = dc.aircon_id
                    left join nodes target_node on target_node.id = dc.node_id
                    left join aircons node_aircon on node_aircon.id = target_node.aircon_id
                    left join control_decisions decision on decision.id = dc.decision_id
                    where direct_aircon.store_id = :store_id
                       or node_aircon.store_id = :store_id
                       or decision.store_id = :store_id
                    order by created_at desc
                    limit :limit
                    """
                    ),
                    {"store_id": store_id, "limit": 500},
                )
                .mappings()
                .all()
            )

        return [
            RecentEventSourceView(
                source_type=row["source_type"],
                source_id=row["source_id"],
                created_at=row["created_at"],
                feedback_type=row["feedback_type"],
                command_type=row["command_type"],
                command_status=row["command_status"],
                command_source=row["command_source"],
                decision_id=row["decision_id"],
                payload=row["payload"] or {},
                location=row["location"],
            )
            for row in rows
        ]
