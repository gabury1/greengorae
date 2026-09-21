"""설정 이력 창구(`GET /mobile/zones/{zone_id}/setpoint-history`)의 실 DB 통합 테스트.

단위 테스트는 시간표 저장소를 대역으로 두므로(`tests/unit/test_zone_setpoint_history_usecase.py`)
심어 둔 파이썬 객체가 그대로 돌아온다 — **저장된 행이 그 모양으로 다시 읽히는지**는 그
그물 밖이다. 이 파일이 그 자리를 맡는다. 로컬 Postgres 가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

이 창구에서만 재야 하는 것이 셋이다.

- **저장된 좌표가 실제 시각으로 펼쳐진다.** `zone_schedules.at` 은 시간대 없는 `time` 이고
  `iso_weekday` 는 smallint 다. 그 둘이 날짜 위에 얹혀 매장 벽시계의 순간이 되는 길은
  파이썬 객체를 심어 두는 대역으로는 한 칸도 안 지난다.
- **자정을 넘는 창이 두 요일의 행을 함께 읽는다.** 요일이 갈린 행들이라 한 문장으로 읽히는지
  (`find_all` 이 존 전량을 낸다)가 실제 표에서만 갈린다.
- **경계가 조인으로만 걸린다.** `zone_schedules` 에 `store_id` 컬럼이 없어서(D3) 매장 술어가
  `zones` 를 지난다 — 조인이 빠져도 SQL 은 유효하고 결과만 틀린다.

NOTE **`required_tables` 를 반드시 넘긴다.** 마이그레이션이 안 붙은 DB 에서 이 파일이
**조용히 skip** 되면 새 창구가 검증 0 인 채로 초록이 된다.
"""

from __future__ import annotations

from datetime import datetime, time
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.common.clock import KST
from app.common.error import AppException, ZoneErrorCode
from app.core.adapters.outbound.persistence.repositories.postgres_zone_repository import (
    PostgresZoneRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_zone_schedule_repository import (
    PostgresZoneScheduleRepository,
)
from app.core.application.zone.schedule.get_zone_setpoint_history_usecase import (
    GetZoneSetpointHistoryUsecase,
)
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService

from tests.integration.conftest import DB_URL, make_integration_engine


# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
STORE_ID = UUID("019701ce-0000-7000-8000-0000000f6a01")
OTHER_STORE_ID = UUID("019701ce-0000-7000-8000-0000000f6a02")
ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f6b01")
# 남의 매장 존. 매장 경계가 실제로 막는지를 재는 유일한 재료다.
FOREIGN_ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f6b02")

MONDAY = 1
TUESDAY = 2
_ZONE_IDS = [ZONE_ID, FOREIGN_ZONE_ID]


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL,
        required_tables={"zone_schedules": "20260821_0001_add_zone_schedules"},
    )
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        # 자식 → 부모 순서다. `zone_schedules` 는 CASCADE 지만 그 사실에 기대지 않고
        # 명시로 지운다 — CASCADE 는 이 파일의 검사 대상이 아니라 전제다.
        conn.execute(
            text("delete from zone_schedules where zone_id = any(:ids)"),
            {"ids": [str(zone_id) for zone_id in _ZONE_IDS]},
        )
        conn.execute(
            text("delete from zones where store_id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )
        conn.execute(
            text("delete from stores where id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )


def _seed(engine) -> None:
    """매장 둘 · 존 둘 · 전환점 넷. 월요일은 낮에 켜고 밤에 끄고, 화요일은 늦게 연다."""
    with engine.begin() as conn:
        for store_id, name in ((STORE_ID, "계단 매장"), (OTHER_STORE_ID, "계단 남의 매장")):
            conn.execute(
                text(
                    """
                    insert into stores (id, name, address, region, store_type, status)
                    values (:id, :name, '주소', '지역', 'CAFE', 'ACTIVE')
                    """
                ),
                {"id": str(store_id), "name": name},
            )
        for zone_id, store_id, name in (
            (ZONE_ID, STORE_ID, "홀"),
            (FOREIGN_ZONE_ID, OTHER_STORE_ID, "남의 홀"),
        ):
            conn.execute(
                text("insert into zones (id, store_id, name) values (:id, :store_id, :name)"),
                {"id": str(zone_id), "store_id": str(store_id), "name": name},
            )
        for zone_id, iso_weekday, at, setpoint_c in (
            (ZONE_ID, MONDAY, time(7, 0), 23),
            (ZONE_ID, MONDAY, time(14, 30), None),
            (ZONE_ID, MONDAY, time(16, 0), 25),
            (ZONE_ID, TUESDAY, time(9, 0), 24),
            # 남의 매장 존에도 같은 좌표를 심는다 — 경계가 빠지면 이 값이 딸려 나온다.
            (FOREIGN_ZONE_ID, MONDAY, time(7, 0), 30),
        ):
            conn.execute(
                text(
                    """
                    insert into zone_schedules (zone_id, iso_weekday, at, setpoint_c, kind)
                    values (:zone_id, :iso_weekday, :at, :setpoint_c, :kind)
                    """
                ),
                {
                    "zone_id": str(zone_id),
                    "iso_weekday": iso_weekday,
                    "at": at,
                    "setpoint_c": setpoint_c,
                    # `kind` 은 `20260920_0001` 이 세운 NOT NULL 칼럼이다 — 이 파일이 재는
                    # 것(설정 계단 펼치기)과 무관해 `setpoint_c` 에서 계산해서 채운다.
                    "kind": "OFF" if setpoint_c is None else "SETPOINT",
                },
            )


def _usecase(engine) -> GetZoneSetpointHistoryUsecase:
    """실 구현 둘을 태운다 — 창구가 재는 것은 저장된 행이 계단으로 펼쳐지는 길 전체다."""
    session_factory = sessionmaker(engine)
    return GetZoneSetpointHistoryUsecase(
        PostgresZoneRepository(session_factory),
        ZoneScheduleService(PostgresZoneScheduleRepository(session_factory)),
    )


def _kst(*, day: int, hour: int, minute: int = 0) -> datetime:
    """2026-08 의 어느 날 매장 벽시계. 8/24 가 월요일이다."""
    return datetime(2026, 8, day, hour, minute, tzinfo=KST)


def _steps(result) -> list[tuple[datetime, int | None]]:
    return [(step.at, step.setpoint_c) for step in result.steps]


def test_저장된_전환점이_창_안의_실제_시각으로_펼쳐진다(engine):
    result = _usecase(engine).execute(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        start=_kst(day=24, hour=12),
        end=_kst(day=24, hour=18),
    )

    # 첫 칸은 창의 시작이고 값은 07:00 전환점이 지배한다 — 끄기는 `None` 으로 그대로 나온다.
    assert _steps(result) == [
        (_kst(day=24, hour=12), 23),
        (_kst(day=24, hour=14, minute=30), None),
        (_kst(day=24, hour=16), 25),
    ]


def test_자정을_넘는_창이_두_요일을_잇는다(engine):
    result = _usecase(engine).execute(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        start=_kst(day=24, hour=20),
        end=_kst(day=25, hour=12),
    )

    # 월요일 16:00 구간이 자정에 끊기고, 화요일 09:00 이 다시 연다.
    assert _steps(result) == [
        (_kst(day=24, hour=20), 25),
        (_kst(day=25, hour=0), None),
        (_kst(day=25, hour=9), 24),
    ]


def test_창_안에_전환점이_없으면_시작_값_한_칸만_나온다(engine):
    result = _usecase(engine).execute(
        store_id=STORE_ID,
        zone_id=ZONE_ID,
        start=_kst(day=24, hour=10),
        end=_kst(day=24, hour=11),
    )

    assert _steps(result) == [(_kst(day=24, hour=10), 23)]


def test_남의_매장_존은_404다(engine):
    # 경계가 `zones` 조인으로만 걸린다 — 빠지면 30도짜리 남의 전환점이 그대로 나온다.
    with pytest.raises(AppException) as caught:
        _usecase(engine).execute(
            store_id=STORE_ID,
            zone_id=FOREIGN_ZONE_ID,
            start=_kst(day=24, hour=12),
            end=_kst(day=24, hour=18),
        )

    assert caught.value.error_code is ZoneErrorCode.ZONE_NOT_FOUND
