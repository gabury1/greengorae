"""FeedbackQueries 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

from datetime import datetime
from typing import Sequence

from sqlalchemy import Text, and_, cast, func, literal, or_, select, tuple_, union_all
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.control import (
    DeviceCommandRow,
)
from app.core.adapters.outbound.persistence.orm.device import AirconRow, NodeRow
from app.core.adapters.outbound.persistence.orm.feedback import ComfortFeedbackRow
from app.core.ports.contracts.store import RecentEventSourceView
from app.core.ports.queries.feedback_queries import FeedbackQueries


class PostgresFeedbackQueries(FeedbackQueries):
    """최근 이벤트 원천(comfort_feedback + device_commands UNION) 조회 구현.

    정본 저장소(`PostgresFeedbackRepository`)와 같은 `sessionmaker`를 받는다 — 정본이
    추가로 받는 주입 설정은 없어서 그대로다.

    전부 읽기 메서드라 `write_tx()`를 쓰지 않는다 — `session_factory()`를 직접 열어
    커밋 없이 `with` 종료 시 Session.close()의 암묵적 rollback으로 닫힌다(정본 쪽
    "메서드 하나 = Session 하나" 경계 그대로).

    정본(postgres_feedback_repository.py)과는 **파일 단위로 남남**이다 — import-linter
    독립성 계약이 파일 단위라 서로 import 하지 않는다. 두 쪽이 공유하는 private
    헬퍼·모듈 상수는 없다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def list_recent_event_sources(
        self,
        *,
        store_id: str,
        command_statuses: Sequence[str],
        command_types: Sequence[str],
        feedback_types: Sequence[str],
        limit: int,
        after: tuple[datetime, str, str] | None,
    ) -> list[RecentEventSourceView]:
        feedback = ComfortFeedbackRow.__table__
        commands = DeviceCommandRow.__table__
        aircons = AirconRow.__table__
        nodes = NodeRow.__table__

        # 노드는 에어컨에 직접 붙거나(direct_aircon) 노드 경유로 붙는다(target_node →
        # node_aircon) — 두 경로 모두 왼쪽조인해 둘 중 있는 쪽의 위치 이름을 쓴다.
        direct_aircon = aircons.alias("direct_aircon")
        target_node = nodes.alias("target_node")
        node_aircon = aircons.alias("node_aircon")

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
            cast(literal("{}"), JSONB).label("payload"),
            cast(literal(None), Text).label("location"),
        ).where(
            feedback.c.store_id == store_id,
            # 표시 대상 판정은 호출측 것이다 — 여기서는 받은 목록을 술어로 옮기기만 한다.
            # 빈 목록이면 `IN ()` 이 아니라 `false` 로 접혀 이 원천이 통째로 빠진다(포트 계약).
            feedback.c.feedback_type.in_(list(feedback_types)),
        )

        command_select = (
            select(
                literal("device_commands").label("source_type"),
                cast(commands.c.id, Text).label("source_id"),
                # D-feedback 판정(잔류·질의조건 — 중복 통합 보류): "이 명령의 대표 시각 =
                # ACK 시각이 있으면 그것, 없으면 생성 시각" 이라는 같은 coalesce 표현이
                # `last_applied_at_expr` 라는 이름으로 한 벌 더 있다. 그 자리를 뽑는 명령:
                #     grep -rHn "last_applied_at_expr" app/ --include=*.py
                #
                # ⚠️ **파일:줄로 인용하지 마라 — 심볼명으로 적어라.** 전 판본이 가리킨
                # `postgres_store_repository.py:729` 는 정본 포트 전환 때 심볼이 옮겨 가면서
                # 죽었다(2026-08-03 재측정: 그 파일의 `acked_at` 히트가 0). 죽은 포인터는
                # "중복이 있다" 는 살아 있는 주장을 확인 불가로 만든다.
                #
                # 도메인에 이 규칙을 쥔 공용 함수가 있는지는 이 명령으로 봐라:
                #     grep -rHn "acked_at" app/core/domain/
                #
                # 여기 잔류가 맞는 이유: 뒤의 order_by+limit 이 이 값을 SQL 안에서 정렬
                # 기준으로 써야 한다(빼면 두 원천을 통째로 끌어와 Python 에서 정렬 — 행 폭증).
                # 중복 자체는 정리 대상으로 남긴다.
                func.coalesce(commands.c.acked_at, commands.c.created_at).label("created_at"),
                cast(literal(None), Text).label("feedback_type"),
                commands.c.command_type.label("command_type"),
                commands.c.status.label("command_status"),
                commands.c.source.label("command_source"),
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
            )
            # D-feedback 판정(잔류·질의조건): device_commands는 매장 소속을 직접 갖지
            # 않고 aircon/node 2경로 중 하나를 거쳐야 매장에 닿는다(위 outerjoin이 그 경로).
            # 이 OR 필터를 빼고 도메인에서 매장 것만 고르려면 전체 매장의 device_commands를
            # 다 끌어와야 한다(이 테이블은 매장 무관 전역 테이블) — 행 폭증.
            # 판단(decision) 경유 경로는 자동제어 철거로 사라졌다 — 그 경로로만 매장에
            # 닿는 명령은 source='AUTO'뿐인데, 그걸 만드는 코드가 이제 없다.
            .where(
                or_(
                    direct_aircon.c.store_id == store_id,
                    node_aircon.c.store_id == store_id,
                ),
                # 위 feedback 쪽과 같은 이유 — 판정은 호출측, 여기는 술어 이전만.
                commands.c.status.in_(list(command_statuses)),
                commands.c.command_type.in_(list(command_types)),
            )
        )

        # UNION 을 서브쿼리로 한 번만 세우고 그 위에서 거른다 — 정렬·keyset 술어가 같은
        # 컬럼 객체를 가리켜야 둘이 갈리지 않는다.
        page = union_all(feedback_select, command_select).subquery()
        # ⚠️ **정렬 튜플과 keyset 튜플은 같아야 한다.** `created_at` 만으로 정렬하면 같은 시각
        # 행들의 순서를 Postgres 가 약속하지 않아 페이지 경계에서 행이 겹치거나 빠진다.
        # 구 판본은 파이썬에서 `(-timestamp, source_type, source_id)` 로 못박고 있었고 그
        # 성질을 여기로 옮긴다. 둘 중 하나만 바꾸면 조용히 어긋난다.
        sort_key = (page.c.created_at, page.c.source_type, page.c.source_id)

        stmt = select(page)
        if after is not None:
            after_created_at, after_source_type, after_source_id = after
            # ⚠️ **단일 튜플 비교로는 안 된다.** 정렬이 혼합 방향이라
            # (`created_at` 은 DESC, 동점 처리 두 칸은 ASC) `(a, b, c) < (:a, :b, :c)` 가
            # 동점 구간에서 반대로 판정한다 — 같은 시각에서는 `source_id` 가 **더 큰** 것이
            # 뒤에 오는데 튜플 비교는 더 작은 것을 요구한다.
            # 그래서 "시각이 더 과거" 이거나 "시각이 같고 동점 키가 뒤" 로 푼다. 구 파이썬이
            # `-timestamp` 로 부호를 뒤집어 한 방향으로 만들었던 것을 SQL 에서는 이렇게 쓴다.
            stmt = stmt.where(
                or_(
                    page.c.created_at < after_created_at,
                    and_(
                        page.c.created_at == after_created_at,
                        tuple_(page.c.source_type, page.c.source_id)
                        > tuple_(literal(after_source_type), literal(after_source_id)),
                    ),
                )
            )
        stmt = stmt.order_by(sort_key[0].desc(), sort_key[1], sort_key[2]).limit(limit)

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
                payload=row["payload"] or {},
                location=row["location"],
            )
            for row in rows
        ]
