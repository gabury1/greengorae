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
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models import ComfortFeedback
from app.core.ports.contracts.store import RecentEventSourceView
from app.core.ports.repositories.feedback_repository import FeedbackRepository


class PostgresFeedbackRepository(FeedbackRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(store 저장소와 동형).

    메서드 하나 = `Session` 하나. 쓰기 메서드는 `write_tx()`(persistence/write_tx.py)로
    열어 정상 종료 시 커밋하고, 읽기 메서드는 `session_factory()`를 직접 열어 커밋 없이
    `with` 종료 시 Session.close()의 암묵 rollback으로 닫힌다.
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
                # D-feedback 판정(잔류·질의조건, store_repository.py:729와 중복 — 통합
                # 보류): "이 명령의 대표 시각 = ACK 시각이 있으면 그것, 없으면 생성
                # 시각"이라는 같은 coalesce 표현이 `postgres_store_repository.py:729`
                # (`last_applied_at_expr`)에도 그대로 존재한다 — 도메인에 이 규칙을 쥔
                # 공용 함수가 없어(grep 확인: app/core/domain/services/ 어디에도 없음)
                # 두 파일에 복제돼 있다. 여기서는 뒤의 order_by+limit이 이 값을 SQL
                # 안에서 정렬 기준으로 써야 하므로(빼면 두 원천 전체를 끌어와 Python에서
                # 정렬해야 함 — 행 폭증) 잔류가 맞지만, 중복 자체는 정리 대상으로 남긴다.
                func.coalesce(commands.c.acked_at, commands.c.created_at).label("created_at"),
                cast(literal(None), Text).label("feedback_type"),
                commands.c.command_type.label("command_type"),
                commands.c.status.label("command_status"),
                commands.c.source.label("command_source"),
                cast(commands.c.decision_id, Text).label("decision_id"),
                commands.c.payload.label("payload"),
                # D-feedback 판정(잔류 — 행 필터 아님, 표시용 매핑): install_location
                # 우선 → name 대체라는 순서는 행 선택/개수에 영향이 없는 표시 조립값이라
                # 옮겨도 행 폭증은 없다. 그래도 여기 두는 이유는 이게 업무 규칙이라기보다
                # `RecentEventSourceView`(읽기 전용 read model) 조립 중 하나일 뿐이라
                # PostgresRepository.md가 허용하는 "프라이빗 변환"의 범주로 본다 —
                # 회수 실익이 없다.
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
            # D-feedback 판정(잔류·질의조건): device_commands는 매장 소속을 직접 갖지
            # 않고 aircon/node/decision 3경로 중 하나를 거쳐야 매장에 닿는다(위 outerjoin
            # 3개가 그 경로). 이 OR 필터를 빼고 도메인에서 매장 것만 고르려면 전체
            # 매장의 device_commands를 다 끌어와야 한다(이 테이블은 매장 무관 전역 테이블) —
            # 행 폭증. `postgres_store_repository.py:740-744`의 latest_command와 같은
            # 3경로 OR을 반복하지만 두 자리 다 이 필터가 빠지면 안 되는 이유가 같다.
            .where(
                or_(
                    direct_aircon.c.store_id == store_id,
                    node_aircon.c.store_id == store_id,
                    decision.c.store_id == store_id,
                )
            )
        )

        union_stmt = union_all(feedback_select, command_select)
        # 이름 있는 bindparam("limit", 500) — 익명 파라미터(:param_N)보다 로그·EXPLAIN에서
        # 바로 읽히도록 이름을 붙였을 뿐, 500이라는 값 자체는 호출자가 조정할 수 없게
        # 여기 하드코딩돼 있다.
        #
        # D-feedback 발견(버그, 은수 판단 대기 — 판정 아님): 이 500을 호출자가 조정할 수
        # 없다는 점이 포트 계약(`feedback_repository.py:34` "페이지네이션은 호출측이 한다")과
        # 어긋난다. 유일한 호출자 `get_mobile_recent_events_usecase.py`는 커서 기반으로
        # 이 500개보다 더 과거 이벤트를 계속 요청할 수 있는 구조(`_sort_key`/`_decode_cursor`)
        # 인데, 이 SQL이 이미 최신 500개로 잘라 넘기므로 500개를 넘는 이력은 usecase
        # 쪽에서 영원히 볼 수 없다(조용한 페이지네이션 유실). 동작을 바꾸면 응답이
        # 달라질 수 있어 이번 작업 범위에서 고치지 않고 사실만 남긴다.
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
