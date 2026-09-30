"""시간표 전환점 종류 `MANUAL`(자동제어 중지) 실 DB 통합 테스트.

`20260930_0001` 이 다시 세운 CHECK 둘(`ck_zone_schedules_kind` 멤버십 ·
`ck_zone_schedules_kind_value` 짝)이 이 종류를 실제로 받고, 어긋난 짝은 실제로 막는지를
잰다. 저장소 왕복과 되돌리기(downgrade) 가드도 여기서 잰다.

픽스처·헬퍼는 형제 파일 둘에서 빌린다 — 스키마 쪽은 `test_zone_schedules_migration_db`,
저장소 쪽은 `test_postgres_zone_schedule_repository_db`. 두 파일이 같은 이름(`engine`)의
픽스처를 각자 들고 있어 모듈째 불러 이 파일의 이름으로 다시 세운다. 로컬 Postgres 가 떠
있을 때만 실행 — 가드 계약은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

import importlib.util
from datetime import time
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.queries.postgres_zone_schedule_queries import (
    PostgresZoneScheduleQueries,
)
from app.common.error import AppException, ZoneErrorCode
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
from app.core.application.zone.schedule.save_zone_schedule_usecase import (
    SaveZoneScheduleUsecase,
    ScheduleOpKind,
    ZoneScheduleOp,
)
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.feedback.enums import FeedbackType
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.services.zone.zone_schedule_edit_service import ZoneScheduleEditService
from tests.integration import test_feedback_hold_db as hold_db
from tests.integration import test_postgres_zone_schedule_queries_db as queries_db
from tests.integration import test_postgres_zone_schedule_repository_db as repository_db
from tests.integration import test_zone_schedules_migration_db as schema_db
from tests.integration.conftest import DB_URL, make_integration_engine

_REQUIRED = {"zone_schedules": "20260930_0001_add_zone_schedule_manual_kind"}


@pytest.fixture()
def schema_engine():
    engine = make_integration_engine(DB_URL, required_tables=_REQUIRED)
    schema_db._cleanup(engine)
    schema_db._seed(engine)
    yield engine
    schema_db._cleanup(engine)
    engine.dispose()


@pytest.fixture()
def repository_engine():
    engine = make_integration_engine(DB_URL, required_tables=_REQUIRED)
    repository_db._cleanup(engine)
    repository_db._seed(engine)
    yield engine
    repository_db._cleanup(engine)
    engine.dispose()


@pytest.fixture()
def queries_engine():
    engine = make_integration_engine(DB_URL, required_tables=_REQUIRED)
    queries_db._cleanup(engine)
    queries_db._seed_zones(engine)
    yield engine
    queries_db._cleanup(engine)
    engine.dispose()


@pytest.fixture()
def wired_engine():
    """창구 배선 그대로 도는 세상 — 화요일 00:00 끄기 · 07:00 24 · 14:40 23 · 18:00 22.

    지금은 KST 화요일 14:00 이다(`hold_db.NOW`).
    """
    engine = make_integration_engine(
        DB_URL,
        required_tables={**_REQUIRED, "zone_schedule_changes": "20260821_0003_add_zone_schedule_changes"},
    )
    hold_db._cleanup(engine)
    hold_db._seed(engine)
    yield engine
    hold_db._cleanup(engine)
    engine.dispose()


def _migration_module():
    """`20260930_0001` 모듈을 경로로 불러온다 — 숫자로 시작해 `import` 문으로는 못 부른다."""
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions"
    path = path / "20260930_0001_add_zone_schedule_manual_kind.py"
    spec = importlib.util.spec_from_file_location("migration_20260930_0001", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------- #
# CHECK                                                                          #
# ---------------------------------------------------------------------------- #


def test_check_accepts_manual_without_a_value(schema_engine) -> None:
    """온도도 규칙도 없는 `MANUAL` 행은 멤버십·짝 CHECK 를 둘 다 지난다."""
    with schema_engine.begin() as conn:
        schema_db._insert(conn, 1, time(12, 0), None, "점심 피크", kind="MANUAL")

    with schema_engine.connect() as conn:
        stored = conn.execute(
            text(
                """
                select kind, setpoint_c, rule, memo from zone_schedules
                where zone_id = :zone_id and iso_weekday = 1 and at = :at
                """
            ),
            {"zone_id": str(schema_db.ZONE_ID), "at": time(12, 0)},
        ).one()

    assert (stored.kind, stored.setpoint_c, stored.rule, stored.memo) == ("MANUAL", None, None, "점심 피크")


def test_check_rejects_manual_with_a_temperature(schema_engine) -> None:
    """`MANUAL` 인데 `setpoint_c` 가 있으면 — 아무것도 안 쏘는 구간에 쏠 값이 실린다."""
    with pytest.raises(IntegrityError):
        with schema_engine.begin() as conn:
            schema_db._insert(conn, 1, time(12, 0), 24, kind="MANUAL")


def test_check_rejects_manual_with_a_rule(schema_engine) -> None:
    """`MANUAL` 인데 `rule` 이 있으면 — 판정하지 않는 구간에 조건이 실린다."""
    with pytest.raises(IntegrityError):
        with schema_engine.begin() as conn:
            schema_db._insert(
                conn, 1, time(12, 0), None, kind="MANUAL", rule=schema_db._SINGLE_CONDITION_RULE
            )


# ---------------------------------------------------------------------------- #
# 저장소 왕복                                                                     #
# ---------------------------------------------------------------------------- #


def test_repository_round_trips_the_manual_kind(repository_engine) -> None:
    """세운 종류가 그대로 돌아온다 — 값 모양이 같은 끄기로 복원되지 않는다."""
    repo = repository_db._repo(repository_engine)
    schedule = ZoneSchedule(
        zone_id=repository_db.ZONE_ID,
        iso_weekday=1,
        at=time(12, 0),
        kind=ScheduleKind.MANUAL,
        memo="점심 피크",
    )

    created = repo.create(store_id=repository_db.STORE_ID, zone_id=repository_db.ZONE_ID, schedule=schedule)

    assert created == schedule
    assert repo.find_all(store_id=repository_db.STORE_ID, zone_id=repository_db.ZONE_ID) == [schedule]
    assert repository_db._kinds(repository_engine, repository_db.ZONE_ID) == [(1, time(12, 0), "MANUAL")]


def test_repository_update_writes_the_manual_kind_both_ways(repository_engine) -> None:
    """고치기가 종류를 그대로 쓴다 — 온도 전환점을 중지로, 중지를 다시 온도로."""
    repo = repository_db._repo(repository_engine)
    repo.create(
        store_id=repository_db.STORE_ID,
        zone_id=repository_db.ZONE_ID,
        schedule=repository_db._schedule(1, time(12, 0), 24),
    )

    to_manual = repo.update(
        store_id=repository_db.STORE_ID,
        zone_id=repository_db.ZONE_ID,
        iso_weekday=1,
        at=time(12, 0),
        mutate=lambda schedule: repository_db._with(schedule, kind=ScheduleKind.MANUAL, setpoint_c=None),
    )
    assert to_manual is not None and to_manual.kind is ScheduleKind.MANUAL
    assert repository_db._kinds(repository_engine, repository_db.ZONE_ID) == [(1, time(12, 0), "MANUAL")]
    assert repository_db._rows(repository_engine, repository_db.ZONE_ID) == [(1, time(12, 0), None)]

    back = repo.update(
        store_id=repository_db.STORE_ID,
        zone_id=repository_db.ZONE_ID,
        iso_weekday=1,
        at=time(12, 0),
        mutate=lambda schedule: repository_db._with(schedule, setpoint_c=24),
    )
    assert back is not None and back.kind is ScheduleKind.SETPOINT
    assert repository_db._kinds(repository_engine, repository_db.ZONE_ID) == [(1, time(12, 0), "SETPOINT")]


# ---------------------------------------------------------------------------- #
# 존별 지금 구간 조회                                                             #
# ---------------------------------------------------------------------------- #


def _manual_switch(engine, zone_id, iso_weekday: int, at: time) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into zone_schedules (zone_id, iso_weekday, at, setpoint_c, kind)
                values (:zone_id, :iso_weekday, :at, NULL, 'MANUAL')
                """
            ),
            {"zone_id": str(zone_id), "iso_weekday": iso_weekday, "at": at},
        )


def _run_of_hall(engine, at: time):
    views = PostgresZoneScheduleQueries(sessionmaker(engine)).find_runs_by_store(
        store_id=queries_db.STORE_ID, iso_weekday=queries_db.MONDAY, at=at
    )
    return next(view for view in views if view.zone_id == queries_db.HALL_ID)


def test_runs_query_carries_the_manual_kind_as_stored(queries_engine) -> None:
    """지금 구간과 다음 구간의 종류가 저장값 그대로 나온다 — 값이 비었다고 끄기로 접지 않는다."""
    queries_db._switch(queries_engine, queries_db.HALL_ID, queries_db.MONDAY, time(7, 0), 26)
    _manual_switch(queries_engine, queries_db.HALL_ID, queries_db.MONDAY, time(12, 0))
    queries_db._switch(queries_engine, queries_db.HALL_ID, queries_db.MONDAY, time(14, 0), 24)

    before = _run_of_hall(queries_engine, time(9, 0))
    assert before.kind is ScheduleKind.SETPOINT
    assert (before.next_switch_at, before.next_schedule_kind, before.next_setpoint_c) == (
        time(12, 0),
        ScheduleKind.MANUAL,
        None,
    )

    during = _run_of_hall(queries_engine, time(13, 10))
    assert during.kind is ScheduleKind.MANUAL
    assert (during.setpoint_c, during.rule) == (None, None)
    assert (during.next_switch_at, during.next_schedule_kind, during.next_setpoint_c) == (
        time(14, 0),
        ScheduleKind.SETPOINT,
        24,
    )


# ---------------------------------------------------------------------------- #
# 창구 배선 — 거절이 실 트랜잭션에서 아무것도 안 남기는가                           #
# ---------------------------------------------------------------------------- #


def _save_usecase(engine) -> SaveZoneScheduleUsecase:
    session_factory = sessionmaker(engine)
    unit_of_work = SqlAlchemyUnitOfWork(session_factory)
    schedules = PostgresZoneScheduleRepository(session_factory)
    changes = PostgresZoneScheduleChangeRepository(session_factory)
    return SaveZoneScheduleUsecase(
        PostgresZoneRepository(session_factory),
        schedules,
        ZoneScheduleEditService(schedules, changes, unit_of_work),
        unit_of_work,
        clock=lambda: hold_db.NOW,
    )


def _save(engine, ops: list[ZoneScheduleOp]):
    return _save_usecase(engine).execute(
        actor_member_id=hold_db.MEMBER_ID,
        cause=ScheduleChangeCause.OWNER,
        store_id=hold_db.STORE_ID,
        zone_id=hold_db.ZONE_ID,
        ops=ops,
    )


def _tuesday(engine) -> list[tuple]:
    with engine.connect() as conn:
        return [
            tuple(row)
            for row in conn.execute(
                text(
                    """
                    select at, kind, setpoint_c, memo from zone_schedules
                    where zone_id = :zone_id and iso_weekday = :weekday order by at
                    """
                ),
                {"zone_id": str(hold_db.ZONE_ID), "weekday": hold_db.TUESDAY},
            )
        ]


def _count(engine, table: str) -> int:
    with engine.connect() as conn:
        return conn.execute(
            text(f"select count(*) from {table} where store_id = :id"), {"id": str(hold_db.STORE_ID)}
        ).scalar_one()


def _op(op: ScheduleOpKind, at: time, **fields) -> ZoneScheduleOp:
    return ZoneScheduleOp(op=op, iso_weekday=hold_db.TUESDAY, at=at, **fields)


def test_a_kindless_update_on_a_manual_row_is_refused_and_leaves_nothing(wired_engine) -> None:
    """종류를 안 실은 `UPDATE` 가 `MANUAL` 행을 가리키면 409 이고, 행·이력·앞선 편집이 다 그대로다."""
    _save(wired_engine, [_op(ScheduleOpKind.CREATE, time(12, 0), kind="MANUAL", memo="점심 피크")])
    before_rows = _tuesday(wired_engine)
    before_changes = _count(wired_engine, "zone_schedule_changes")
    assert (time(12, 0), "MANUAL", None, "점심 피크") in before_rows

    with pytest.raises(AppException) as raised:
        _save(
            wired_engine,
            [
                _op(ScheduleOpKind.CREATE, time(9, 0), kind="SETPOINT", setpoint_c=25),
                _op(ScheduleOpKind.UPDATE, time(12, 0), memo="메모만 고친다"),
            ],
        )

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_KIND_REQUIRED
    # 끄기로 바뀌지 않았고, 같은 요청의 앞선 09:00 세우기도 그 이력도 되감겼다.
    assert _tuesday(wired_engine) == before_rows
    assert _count(wired_engine, "zone_schedule_changes") == before_changes


def test_a_kinded_update_turns_the_midnight_row_into_manual(wired_engine) -> None:
    """요일 경계(`00:00`) 전환점을 `MANUAL` 로 바꾸는 편집이 실 CHECK 를 지난다."""
    _save(wired_engine, [_op(ScheduleOpKind.UPDATE, time(0, 0), kind="MANUAL")])

    assert _tuesday(wired_engine)[0] == (time(0, 0), "MANUAL", None, None)


def test_feedback_in_a_manual_run_is_refused_and_leaves_no_row(wired_engine) -> None:
    """그 구간의 누름은 409 이고 `comfort_feedback` 도 시간표도 이력도 안 남는다."""
    _save(wired_engine, [_op(ScheduleOpKind.CREATE, time(13, 0), kind="MANUAL")])
    before_rows = _tuesday(wired_engine)
    before_changes = _count(wired_engine, "zone_schedule_changes")
    session = MobileSession(
        member_id=str(hold_db.MEMBER_ID), store_id=str(hold_db.STORE_ID), store_role="owner"
    )

    with pytest.raises(AppException) as raised:
        hold_db._usecase(wired_engine).execute(session, FeedbackType.STEP_UP, hold_db.ZONE_ID)

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_MANUAL_RUN
    assert _count(wired_engine, "comfort_feedback") == 0
    assert _tuesday(wired_engine) == before_rows
    assert _count(wired_engine, "zone_schedule_changes") == before_changes


def test_a_hold_stops_at_a_manual_switch_and_plants_no_restore(wired_engine) -> None:
    """14:00 +1·60분인데 14:30 이 `MANUAL` 이다 — 14:00 만 서고 15:00 복귀도 14:40 밀기도 없다."""
    _save(wired_engine, [_op(ScheduleOpKind.CREATE, time(14, 30), kind="MANUAL")])
    session = MobileSession(
        member_id=str(hold_db.MEMBER_ID), store_id=str(hold_db.STORE_ID), store_role="owner"
    )

    result = hold_db._usecase(wired_engine).execute(
        session, FeedbackType.STEP_UP, hold_db.ZONE_ID, hold_minutes=60
    )

    assert [(at, kind, setpoint_c) for at, kind, setpoint_c, _ in _tuesday(wired_engine)] == [
        (time(0, 0), "OFF", None),
        (time(7, 0), "SETPOINT", 24),
        (time(14, 0), "SETPOINT", 25),
        (time(14, 30), "MANUAL", None),
        (time(14, 40), "SETPOINT", 23),
        (time(18, 0), "SETPOINT", 22),
    ]
    assert result.schedule.outcome == "APPLIED"
    assert result.schedule.effective_until == time(14, 30)
    assert (result.schedule.interrupted_by_off_run, result.schedule.stopped_by_rule) == (False, False)


# ---------------------------------------------------------------------------- #
# 되돌리기                                                                        #
# ---------------------------------------------------------------------------- #


def _run(conn, step) -> None:
    """마이그레이션의 한 방향을 받은 연결 위에서 돌린다 — 커밋은 부르는 쪽이 정한다."""
    with Operations.context(MigrationContext.configure(conn)):
        step()


def test_downgrade_stops_while_a_manual_row_remains(schema_engine) -> None:
    """`MANUAL` 행이 남아 있으면 되돌리기가 멈춘다 — 그 행을 지우지도 바꾸지도 않는다.

    DDL 을 트랜잭션 하나 안에서 돌리고 끝에 롤백한다(`test_hub_whitelist_revision_migration_db`
    와 같은 근거) — 공유 DB 의 스키마를 전역으로 바꾸면 형제 통합 테스트가 거짓 실패한다.
    """
    module = _migration_module()
    with schema_engine.connect() as conn:
        transaction = conn.begin()
        try:
            schema_db._insert(conn, 1, time(12, 0), None, kind="MANUAL")
            with pytest.raises(RuntimeError, match="MANUAL"):
                _run(conn, module.downgrade)
            remaining = conn.execute(
                text("select kind from zone_schedules where zone_id = :zone_id"),
                {"zone_id": str(schema_db.ZONE_ID)},
            ).scalars()
            assert list(remaining) == ["MANUAL"]
        finally:
            transaction.rollback()


def test_down_then_up_restores_the_manual_branch(schema_engine) -> None:
    """되돌리면 세 갈래라 `MANUAL` 이 막히고, 다시 올리면 받는다. 끝에 롤백한다."""
    module = _migration_module()
    with schema_engine.connect() as conn:
        transaction = conn.begin()
        try:
            _run(conn, module.downgrade)
            with pytest.raises(IntegrityError):
                with conn.begin_nested():
                    schema_db._insert(conn, 1, time(12, 0), None, kind="MANUAL")
            # 세 갈래는 그대로 받는다.
            schema_db._insert(conn, 1, time(13, 0), None, kind="OFF")
            schema_db._insert(conn, 1, time(14, 0), 24, kind="SETPOINT")

            _run(conn, module.upgrade)
            schema_db._insert(conn, 1, time(12, 0), None, kind="MANUAL")
        finally:
            transaction.rollback()
