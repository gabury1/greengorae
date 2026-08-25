"""FeedbackRepository 포트의 Postgres 구현 어댑터 — comfort_feedback 한 행의 저장.

업무 판정은 하지 않는다. 어휘와 식별자는 엔티티가 이미 정했고, 여기는 Row 로 옮겨
INSERT 하고 되읽은 행으로 엔티티를 다시 세우는 변환·왕복만 한다.

최근 이벤트 원천 조회 투영(`list_recent_event_sources`)은 여기 없다 —
postgres_feedback_queries.py 소관이며 그쪽과는 파일 단위로 남남이다(import-linter
독립성 계약).
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import insert, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.feedback import ComfortFeedbackRow
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models import ComfortFeedback
from app.core.ports.repositories.feedback_repository import FeedbackRepository


class PostgresFeedbackRepository(FeedbackRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(store 저장소와 동형).

    메서드 하나 = `Session` 하나. 쓰기 메서드는 `write_tx()`(persistence/write_tx.py)로
    열어 정상 종료 시 커밋하고, 읽기 메서드는 `session_factory()` 를 직접 열어 커밋 없이
    `with` 종료 시 `Session.close()` 의 암묵적 rollback 으로 닫는다 — **어느 헬퍼를
    쓰는지가 곧 그 메서드의 읽기/쓰기 구분이다**(형제 어댑터들과 같은 규율).

    조인 투영(`list_recent_event_sources`)은 여전히 이 파일 밖이다 — 여기 읽기 슬롯은
    엔티티 한 건을 그대로 복원하는 자리다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def create(self, feedback: ComfortFeedback) -> ComfortFeedback:
        # 정본 C 슬롯. 식별자는 엔티티가 들고 오고(`ComfortFeedback.record` 의 uuid7)
        # 어휘(`FeedbackType`)도 엔티티가 이미 걸렀다 — 여기서는 옮기기만 한다.
        comfort_feedback = ComfortFeedbackRow.__table__
        with write_tx(self.session_factory) as session:
            row = (
                session.execute(
                    insert(comfort_feedback)
                    # NOTE `created_at` 을 **일부러 안 넣는다** — `server_default now()`
                    # (DB 시계)를 받는다. **엔티티가 `created_at` 을 들고 와도 그 값을
                    # 쓰지 않는다**(`record(now=…)` 의 앱 시계 값은 여기서 버려진다).
                    # 아래 RETURNING 이 DB 가 찍은 값을 되읽어 반환 엔티티를 세우므로,
                    # 입력 엔티티와 반환 엔티티의 `created_at` 이 다를 수 있다 —
                    # 정본은 반환값이다. 이 비대칭을 없애려고 `created_at=feedback.created_at`
                    # 을 넣지 마라. clock 규약 §4 의 (a)·(b) 를 둘 다 어긴다:
                    #   (a) `postgres_store_queries` 의 `latest_pause` 가 이 컬럼을
                    #       `>= now() - make_interval(…분)` 으로 DB 시계와 **직접 비교**
                    #       한다 — 앱 시계를 섞으면 skew 만큼 "자동제어 중지 창"이
                    #       늘거나 준다.
                    #   (b) `postgres_feedback_queries` 가 이 컬럼과
                    #       `device_commands.created_at` 을 `union_all` 한 뒤
                    #       `order_by(created_at desc)` + 커서로 자른다 — 한쪽만 앱
                    #       시계가 되면 커서가 항목을 건너뛰거나 중복시킨다.
                    # 규약 정본: app/common/clock.py
                    .values(
                        id=feedback.id,
                        store_id=feedback.store_id,
                        member_id=feedback.member_id,
                        # 못 정한 존은 None 이 그대로 NULL 로 들어간다 — 여기서 판정하지
                        # 않는다(그 존이 이 매장 것인지는 유즈케이스가 앞에서 봤다).
                        zone_id=feedback.zone_id,
                        feedback_type=feedback.feedback_type,
                    )
                    .returning(
                        comfort_feedback.c.id,
                        comfort_feedback.c.store_id,
                        comfort_feedback.c.member_id,
                        comfort_feedback.c.zone_id,
                        comfort_feedback.c.feedback_type,
                        comfort_feedback.c.created_at,
                    )
                )
                .mappings()
                .one()
            )

        return ComfortFeedback(
            id=row["id"],
            store_id=row["store_id"],
            member_id=row["member_id"],
            zone_id=row["zone_id"],
            feedback_type=row["feedback_type"],
            created_at=row["created_at"],
        )

    def find(self, *, store_id: UUID, feedback_id: UUID) -> ComfortFeedback | None:
        """정본 R 슬롯 — 경계 술어를 함께 걸어 한 행을 읽는다.

        경계가 이 표의 컬럼 하나로 걸린다(`comfort_feedback.store_id`). 빼면 클라이언트가
        준 id 하나로 남의 매장 피드백이 그대로 나온다.

        **`for_update` 를 안 받는다.** 이 행은 저장된 뒤로 안 바뀌므로 잠가서 줄 세울 경합이
        없다 — 읽는 쪽이 이것을 근거로 고치는 것은 `zone_schedules` 이고 그 락은 그쪽
        저장소가 잡는다.
        """
        comfort_feedback = ComfortFeedbackRow.__table__
        statement = select(comfort_feedback).where(
            comfort_feedback.c.id == feedback_id,
            comfort_feedback.c.store_id == store_id,
        )
        with self.session_factory() as session:
            row = session.execute(statement).mappings().one_or_none()
        if row is None:
            # 부재와 경계 밖을 가르지 않는다 — 포트 계약이 둘을 같은 `None` 으로 말한다.
            return None
        return ComfortFeedback(
            id=row["id"],
            store_id=row["store_id"],
            member_id=row["member_id"],
            zone_id=row["zone_id"],
            feedback_type=row["feedback_type"],
            created_at=row["created_at"],
        )
