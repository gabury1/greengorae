"""유지 시간 피드백이 실 DB 의 `zone_schedules` 에 두 전환점을 남기는지 — 창구 배선 그대로.

단위 테스트는 대역 위라 복귀 값을 읽는 순간(첫 쓰기 콜백 안)이 실 트랜잭션·존 락 위에서도
같은 값을 읽는지는 못 잰다. 로컬 Postgres 가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from datetime import datetime, time, timezone
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.repositories.postgres_feedback_repository import (
    PostgresFeedbackRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_zone_repository import (
    PostgresZoneRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_zone_schedule_change_repository import (
    PostgresZoneScheduleChangeRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_zone_schedule_repository import (
    PostgresZoneScheduleRepository,
)
from app.core.adapters.outbound.persistence.sqlalchemy_unit_of_work import SqlAlchemyUnitOfWork
from app.core.application.feedback.create_feedback_usecase import CreateFeedbackUsecase
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.feedback.enums import FeedbackType
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.services.zone.zone_schedule_edit_service import ZoneScheduleEditService
from app.core.domain.services.zone.zone_schedule_feedback_service import ZoneScheduleFeedbackService
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService

from tests.integration.conftest import DB_URL, make_integration_engine

# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다.
STORE_ID = UUID("019701ce-0000-7000-8000-0000000f7a01")
ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f7b01")
MEMBER_ID = UUID("019701ce-0000-7000-8000-0000000f7c01")

# UTC 05:00 = KST 14:00, 2026-09-22 는 화요일이다.
NOW = datetime(2026, 9, 22, 5, 0, tzinfo=timezone.utc)
TUESDAY = 2


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL,
        required_tables={
            "zone_schedules": "20260821_0001_add_zone_schedules",
            "zone_schedule_changes": "20260821_0003_add_zone_schedule_changes",
        },
    )
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        # 자식 → 부모 순서다(FK 방향이 그렇다).
        conn.execute(text("delete from zone_schedule_changes where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from comfort_feedback where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from zone_schedules where zone_id = :id"), {"id": str(ZONE_ID)})
        conn.execute(text("delete from zones where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from members where id = :id"), {"id": str(MEMBER_ID)})


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '유지 시간 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text("insert into zones (id, store_id, name) values (:id, :store_id, '홀')"),
            {"id": str(ZONE_ID), "store_id": str(STORE_ID)},
        )
        conn.execute(
            text(
                """
                insert into members (id, name, oauth_provider, oauth_subject, status)
                values (:id, '유지 시간 회원', 'google', :subject, 'active')
                """
            ),
            {"id": str(MEMBER_ID), "subject": f"feedback-hold:{MEMBER_ID}"},
        )
    schedules = PostgresZoneScheduleRepository(sessionmaker(engine))
    for at, setpoint_c in ((time(0, 0), None), (time(7, 0), 24), (time(14, 40), 23), (time(18, 0), 22)):
        schedules.create(
            store_id=STORE_ID,
            zone_id=ZONE_ID,
            schedule=ZoneSchedule.of_value(
                zone_id=ZONE_ID, iso_weekday=TUESDAY, at=at, setpoint_c=setpoint_c
            ),
        )


def _usecase(engine) -> CreateFeedbackUsecase:
    session_factory = sessionmaker(engine)
    unit_of_work = SqlAlchemyUnitOfWork(session_factory)
    schedules = PostgresZoneScheduleRepository(session_factory)
    changes = PostgresZoneScheduleChangeRepository(session_factory)
    return CreateFeedbackUsecase(
        PostgresFeedbackRepository(session_factory),
        PostgresZoneRepository(session_factory),
        changes,
        ZoneScheduleService(schedules),
        ZoneScheduleFeedbackService(schedules),
        ZoneScheduleEditService(schedules, changes, unit_of_work),
        unit_of_work,
        clock=lambda: NOW,
    )


def test_유지_시간_피드백이_누른_시각과_복귀_시각에_전환점을_남긴다(engine):
    """14:00 +1·60분 — 14:00 25 · 14:40 24(밀림) · 15:00 23(복귀, 밀리기 전 값) · 18:00 22."""
    session = MobileSession(member_id=str(MEMBER_ID), store_id=str(STORE_ID), store_role="owner")

    result = _usecase(engine).execute(session, FeedbackType.STEP_UP, ZONE_ID, hold_minutes=60)

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                select at, setpoint_c from zone_schedules
                where zone_id = :zone_id and iso_weekday = :weekday order by at
                """
            ),
            {"zone_id": str(ZONE_ID), "weekday": TUESDAY},
        ).all()
        causes = conn.execute(
            text("select distinct group_id, cause from zone_schedule_changes where zone_id = :zone_id"),
            {"zone_id": str(ZONE_ID)},
        ).all()

    assert [(row.at, row.setpoint_c) for row in rows] == [
        (time(0, 0), None),
        (time(7, 0), 24),
        (time(14, 0), 25),
        (time(14, 40), 24),
        (time(15, 0), 23),
        (time(18, 0), 22),
    ]
    assert [(row.group_id, row.cause) for row in causes] == [(result.schedule.group_id, "FEEDBACK")]
    assert result.schedule.effective_until == time(15, 0)
