"""FeedbackRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

from sqlalchemy import Text, bindparam, cast, func, insert, literal, or_, select, union_all
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.core.adapters.outbound.persistence.orm.control import (
    ControlDecisionRow,
    DeviceCommandRow,
)
from app.core.adapters.outbound.persistence.orm.device import AirconRow, NodeRow
from app.core.adapters.outbound.persistence.orm.feedback import ComfortFeedbackRow
from app.core.domain.models import ComfortFeedback
from app.core.ports.contracts.store import RecentEventSourceView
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
        feedback = ComfortFeedbackRow.__table__
        with self.session_factory() as session:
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
            session.commit()

        return ComfortFeedback(
            id=row["id"],
            store_id=row["store_id"],
            member_id=row["member_id"],
            feedback_type=row["feedback_type"],
            created_at=row["created_at"],
        )

    def list_mobile_recent_event_sources(self, store_id: str) -> list[RecentEventSourceView]:
        feedback = ComfortFeedbackRow.__table__
        commands = DeviceCommandRow.__table__
        aircons = AirconRow.__table__
        nodes = NodeRow.__table__
        decisions = ControlDecisionRow.__table__

        # 노드는 에어컨에 직접 붙거나(direct_aircon) 노드 경유로 붙는다(target_node →
        # node_aircon) — 두 경로 모두 왼쪽조인해 둘 중 있는 쪽의 위치 이름을 쓴다.
        direct_aircon = aircons.alias("direct_aircon")
        target_node = nodes.alias("target_node")
        node_aircon = aircons.alias("node_aircon")
        decision = decisions.alias("decision")

        # comfort_feedback 쪽: 명령 계열 컬럼은 없으니 NULL을 원래 타입(text/jsonb)으로
        # 캐스팅해 채운다 — UNION ALL 양쪽의 컬럼 타입이 안 맞으면 postgres가 거부한다.
        feedback_select = select(
            literal("comfort_feedback").label("source_type"),
            cast(feedback.c.id, Text).label("source_id"),
            feedback.c.created_at.label("created_at"),
            feedback.c.feedback_type.label("feedback_type"),
            cast(literal(None), Text).label("command_type"),
            cast(literal(None), Text).label("command_status"),
            cast(literal(None), Text).label("command_source"),
            cast(literal(None), Text).label("decision_id"),
            cast(literal("{}"), JSONB).label("payload"),
            cast(literal(None), Text).label("location"),
        ).where(feedback.c.store_id == store_id)

        command_select = (
            select(
                literal("device_commands").label("source_type"),
                cast(commands.c.id, Text).label("source_id"),
                func.coalesce(commands.c.acked_at, commands.c.created_at).label("created_at"),
                cast(literal(None), Text).label("feedback_type"),
                commands.c.command_type.label("command_type"),
                commands.c.status.label("command_status"),
                commands.c.source.label("command_source"),
                cast(commands.c.decision_id, Text).label("decision_id"),
                commands.c.payload.label("payload"),
                func.coalesce(
                    direct_aircon.c.install_location,
                    direct_aircon.c.name,
                    target_node.c.install_location,
                    target_node.c.name,
                ).label("location"),
            )
            .select_from(
                commands.outerjoin(direct_aircon, direct_aircon.c.id == commands.c.aircon_id)
                .outerjoin(target_node, target_node.c.id == commands.c.node_id)
                .outerjoin(node_aircon, node_aircon.c.id == target_node.c.aircon_id)
                .outerjoin(decision, decision.c.id == commands.c.decision_id)
            )
            .where(
                or_(
                    direct_aircon.c.store_id == store_id,
                    node_aircon.c.store_id == store_id,
                    decision.c.store_id == store_id,
                )
            )
        )

        union_stmt = union_all(feedback_select, command_select)
        # 이름 있는 bindparam("limit", ...) — 익명 파라미터(:param_N)보다 로그·EXPLAIN에서
        # 바로 읽혀 원래 `:limit` 명명 바인드와 같은 뜻을 유지한다.
        stmt = union_stmt.order_by(union_stmt.selected_columns.created_at.desc()).limit(
            bindparam("limit", 500)
        )

        with self.session_factory() as session:
            rows = session.execute(stmt).mappings().all()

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
