"""매장 단위 시간표 조회(`ZoneScheduleQueries`) 실 DB 통합 테스트.

단위 테스트는 창구 쪽 대역(`tests/unit/test_zone_usecases.py`)이라 *"두 칸이 언제 비는가"*
까지만 본다 — `DISTINCT ON` 이 존마다 **어느 행**을 남기는지, 두 문장의 정렬 방향이 서로
반대인 것이 실제로 *"앞선 마지막"* 과 *"뒤따르는 첫"* 을 내는지, 매장 경계가 조인으로만
걸리는지는 그 그물 밖이다. 이 파일이 그 자리를 맡는다. 로컬 Postgres 가 떠 있을 때만 실행
— 없으면 skip. 가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

이 조회에서만 재야 하는 것이 넷이다.

- **존 N개가 한 번에 나온다.** 이 슬롯의 존재 이유가 그것이다(존마다 `ZoneScheduleService`
  를 부르면 N+1). 존이 여럿인 채로 한 번 물어 각자 제 답을 들고 나오는지를 잰다.
- **`DISTINCT ON` 의 정렬이 곧 답이다.** 방향이 뒤집혀도 문장은 유효하고 결과도 그럴듯해서,
  같은 존 같은 요일에 전환점이 여럿 쌓인 상태라야 갈린다.
- **경계 두 개가 서로 다르다.** 지금 구간은 `at` 을 포함하고 다음 전환은 배제한다 —
  전환점 위에 정확히 선 시각에서만 갈린다.
- **경계가 조인으로만 걸린다.** `zone_schedules` 에 `store_id` 컬럼이 없어서(D3) 매장
  술어가 `zones` 를 지난다 — 조인이 빠져도 SQL 은 유효하고 결과만 틀린다.

NOTE **`required_tables` 를 반드시 넘긴다.** 마이그레이션이 안 붙은 DB 에서 이 파일이
**조용히 skip** 되면 새 조회 구현이 검증 0 인 채로 초록이 된다.
"""

from __future__ import annotations

import json
from datetime import time
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.queries.postgres_zone_schedule_queries import (
    PostgresZoneScheduleQueries,
)
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind

from tests.integration.conftest import DB_URL, make_integration_engine


# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
STORE_ID = UUID("019701ce-0000-7000-8000-0000000f4a01")
OTHER_STORE_ID = UUID("019701ce-0000-7000-8000-0000000f4a02")
HALL_ID = UUID("019701ce-0000-7000-8000-0000000f4b01")
KITCHEN_ID = UUID("019701ce-0000-7000-8000-0000000f4b02")
TERRACE_ID = UUID("019701ce-0000-7000-8000-0000000f4b03")
# 남의 매장 존. 매장 경계가 실제로 막는지를 재는 유일한 재료다.
FOREIGN_ZONE_ID = UUID("019701ce-0000-7000-8000-0000000f4b04")

MONDAY = 1
TUESDAY = 2
_ZONE_IDS = [HALL_ID, KITCHEN_ID, TERRACE_ID, FOREIGN_ZONE_ID]


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL,
        required_tables={"zone_schedules": "20260821_0001_add_zone_schedules"},
    )
    _cleanup(engine)
    _seed_zones(engine)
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


def _seed_zones(engine) -> None:
    with engine.begin() as conn:
        for store_id, name in ((STORE_ID, "시간표조회 매장"), (OTHER_STORE_ID, "시간표조회 남의 매장")):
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
            (HALL_ID, STORE_ID, "홀"),
            (KITCHEN_ID, STORE_ID, "주방"),
            (TERRACE_ID, STORE_ID, "테라스"),
            (FOREIGN_ZONE_ID, OTHER_STORE_ID, "남의 홀"),
        ):
            conn.execute(
                text("insert into zones (id, store_id, name) values (:id, :store_id, :name)"),
                {"id": str(zone_id), "store_id": str(store_id), "name": name},
            )


def _switch(engine, zone_id: UUID, iso_weekday: int, at: time, setpoint_c: int | None) -> None:
    """전환점 하나를 직접 심는다 — 저장소를 안 지난다(이 파일이 재는 것은 읽기다).

    `kind` 은 `20260920_0001` 이 세운 NOT NULL 칼럼이다 — 이 파일이 재는 것(존별 실행
    조회)과 무관해 `setpoint_c` 에서 그대로 계산해서 채운다(`ZoneSchedule.kind` 와 같은
    규칙).
    """
    kind = "OFF" if setpoint_c is None else "SETPOINT"
    with engine.begin() as conn:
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
                "kind": kind,
            },
        )


def _rule_switch(engine, zone_id: UUID, iso_weekday: int, at: time, rule: dict) -> None:
    """규칙 전환점 하나를 직접 심는다(S4) — `setpoint_c` 는 없고 `rule` jsonb 만 있다."""
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into zone_schedules (zone_id, iso_weekday, at, setpoint_c, kind, rule)
                values (:zone_id, :iso_weekday, :at, NULL, 'RULE', CAST(:rule AS jsonb))
                """
            ),
            {"zone_id": str(zone_id), "iso_weekday": iso_weekday, "at": at, "rule": json.dumps(rule)},
        )


def _runs(engine, *, iso_weekday: int = MONDAY, at: time) -> dict[UUID, tuple]:
    views = PostgresZoneScheduleQueries(sessionmaker(engine)).find_runs_by_store(
        store_id=STORE_ID, iso_weekday=iso_weekday, at=at
    )
    return {view.zone_id: (view.setpoint_c, view.next_switch_at) for view in views}


def test_존_셋이_한_번에_각자의_답을_들고_나온다(engine):
    """존마다 묻지 않고도 존별 답이 갈려 나오는가 — 이 슬롯이 선 이유가 이것이다."""
    _switch(engine, HALL_ID, MONDAY, time(7, 0), 26)
    _switch(engine, HALL_ID, MONDAY, time(22, 0), None)
    _switch(engine, KITCHEN_ID, MONDAY, time(9, 0), 24)

    runs = _runs(engine, at=time(18, 0))

    assert runs[HALL_ID] == (26, time(22, 0))
    assert runs[KITCHEN_ID] == (24, None)
    # 시간표가 빈 존은 줄이 아예 안 선다 — 답이 두 `None` 인 줄과 같기 때문이다.
    assert TERRACE_ID not in runs


def test_같은_요일에_전환점이_쌓여도_앞선_마지막과_뒤따르는_첫을_집는다(engine):
    """`DISTINCT ON` 의 정렬 방향이 뒤집히면 여기가 빨개진다 — 둘의 방향이 서로 반대다."""
    for at, setpoint_c in ((time(7, 0), 26), (time(12, 0), 25), (time(20, 0), 24), (time(22, 0), None)):
        _switch(engine, HALL_ID, MONDAY, at, setpoint_c)

    runs = _runs(engine, at=time(18, 0))

    # 이르게 집으면 26(07:00), 다음을 늦게 집으면 22:00 이 나온다.
    assert runs[HALL_ID] == (25, time(20, 0))


def test_전환점_위에_정확히_선_시각은_지금_구간에만_잡힌다(engine):
    """앞은 포함(`at <= ?`) 뒤는 배제(`at > ?`) — 갈라야 한 전환점이 두 칸에 겹치지 않는다."""
    _switch(engine, HALL_ID, MONDAY, time(12, 0), 25)
    _switch(engine, HALL_ID, MONDAY, time(20, 0), 24)

    runs = _runs(engine, at=time(12, 0))

    assert runs[HALL_ID] == (25, time(20, 0))


def test_다른_요일의_전환점은_안_섞인다(engine):
    """자정을 넘겨 찾지 않는다 — 다음 날은 그 날의 시간표가 연다."""
    _switch(engine, HALL_ID, MONDAY, time(7, 0), 26)
    _switch(engine, HALL_ID, TUESDAY, time(6, 0), 24)

    runs = _runs(engine, at=time(18, 0))

    assert runs[HALL_ID] == (26, None)


def test_남의_매장_존은_안_나온다(engine):
    """경계가 `zones` 조인으로만 걸린다 — 빠져도 SQL 은 유효하고 결과만 틀린다."""
    _switch(engine, FOREIGN_ZONE_ID, MONDAY, time(7, 0), 26)

    runs = _runs(engine, at=time(18, 0))

    assert runs == {}


# ---------------------------------------------------------------------------
# kind — S2: `find_runs_by_store` 가 `setpoint_c` 뿐 아니라 저장된 `kind` 도 낸다
# ---------------------------------------------------------------------------


def _kinds(engine, *, iso_weekday: int = MONDAY, at: time) -> dict[UUID, str]:
    views = PostgresZoneScheduleQueries(sessionmaker(engine)).find_runs_by_store(
        store_id=STORE_ID, iso_weekday=iso_weekday, at=at
    )
    return {view.zone_id: view.kind.value for view in views}


def test_지금_구간의_kind가_저장값_그대로_나온다(engine):
    """`setpoint_c` 에서 계산하지 않는다 — 저장된 `kind` 칼럼을 그대로 집는다."""
    _switch(engine, HALL_ID, MONDAY, time(7, 0), 26)
    _switch(engine, HALL_ID, MONDAY, time(22, 0), None)

    assert _kinds(engine, at=time(12, 0))[HALL_ID] == "SETPOINT"
    assert _kinds(engine, at=time(23, 0))[HALL_ID] == "OFF"


def test_지금_구간이_없는_존의_kind는_OFF다(engine):
    """그 요일의 앞선 전환점이 아예 없는 존 — 답이 없는 것도 "지금은 꺼짐" 과 같은 뜻이다."""
    # HALL_ID 는 09:00 부터만 켜진다 — 그 전 시각에는 앞선 전환점이 없다.
    _switch(engine, HALL_ID, MONDAY, time(9, 0), 26)

    assert _kinds(engine, at=time(7, 0))[HALL_ID] == "OFF"


def test_지금_구간의_rule이_저장값_그대로_나온다(engine):
    """S4 C5 — `rule` 도 `kind`·`setpoint_c` 와 같은 문장에서 집는다."""
    rule = {
        "rules": [
            {
                "id": "high-temp",
                "comparison": "AT_LEAST",
                "threshold_c": 25,
                "action": "SETPOINT",
                "setpoint_c": 23,
            }
        ]
    }
    _rule_switch(engine, HALL_ID, MONDAY, time(7, 0), rule)

    views = PostgresZoneScheduleQueries(sessionmaker(engine)).find_runs_by_store(
        store_id=STORE_ID, iso_weekday=MONDAY, at=time(7, 30)
    )
    view = next(v for v in views if v.zone_id == HALL_ID)

    assert view.kind is ScheduleKind.RULE
    assert view.setpoint_c is None
    assert view.rule is not None
    assert view.rule.rules[0].id == "high-temp"
    assert view.rule.rules[0].setpoint_c == 23


def test_SETPOINT_구간은_rule이_없다(engine):
    _switch(engine, HALL_ID, MONDAY, time(7, 0), 26)

    views = PostgresZoneScheduleQueries(sessionmaker(engine)).find_runs_by_store(
        store_id=STORE_ID, iso_weekday=MONDAY, at=time(7, 30)
    )
    view = next(v for v in views if v.zone_id == HALL_ID)

    assert view.rule is None


# ---------------------------------------------------------------------------
# 다음 구간의 종류·설정 온도 — 점주 앱의 *"오후 3시에 24℃로 바뀌어요"*
# ---------------------------------------------------------------------------


def _next(engine, *, iso_weekday: int = MONDAY, at: time) -> dict[UUID, tuple]:
    views = PostgresZoneScheduleQueries(sessionmaker(engine)).find_runs_by_store(
        store_id=STORE_ID, iso_weekday=iso_weekday, at=at
    )
    return {
        view.zone_id: (
            view.next_switch_at,
            view.next_schedule_kind.value if view.next_schedule_kind is not None else None,
            view.next_setpoint_c,
        )
        for view in views
    }


def test_다음_구간이_설정온도면_종류와_온도를_함께_낸다(engine):
    _switch(engine, HALL_ID, MONDAY, time(7, 0), 26)
    _switch(engine, HALL_ID, MONDAY, time(15, 0), 24)

    assert _next(engine, at=time(12, 0))[HALL_ID] == (time(15, 0), "SETPOINT", 24)


def test_다음_구간이_끄기면_온도가_없다(engine):
    _switch(engine, HALL_ID, MONDAY, time(7, 0), 26)
    _switch(engine, HALL_ID, MONDAY, time(22, 0), None)

    assert _next(engine, at=time(12, 0))[HALL_ID] == (time(22, 0), "OFF", None)


def test_다음_구간이_규칙이면_온도가_없다(engine):
    _switch(engine, HALL_ID, MONDAY, time(7, 0), 26)
    _rule_switch(
        engine,
        HALL_ID,
        MONDAY,
        time(14, 0),
        {
            "rules": [
                {
                    "id": "high-temp",
                    "comparison": "AT_LEAST",
                    "threshold_c": 25,
                    "action": "SETPOINT",
                    "setpoint_c": 23,
                }
            ]
        },
    )

    assert _next(engine, at=time(12, 0))[HALL_ID] == (time(14, 0), "RULE", None)


def test_다음_전환이_없으면_종류와_온도도_없다(engine):
    """다음 날 전환점을 끌어오지 않는다 — 시각이 비면 두 칸도 함께 빈다."""
    _switch(engine, HALL_ID, MONDAY, time(7, 0), 26)
    _switch(engine, HALL_ID, TUESDAY, time(6, 0), 24)

    assert _next(engine, at=time(12, 0))[HALL_ID] == (None, None, None)


def test_다음_구간은_지금_구간이_아니라_뒤따르는_첫_전환점의_값이다(engine):
    """지금 값과 다음 값을 뒤바꿔 집으면 화면이 지금 온도를 "바뀔 온도" 로 그린다."""
    for at, setpoint_c in ((time(7, 0), 26), (time(12, 0), 25), (time(15, 0), 24), (time(20, 0), 23)):
        _switch(engine, HALL_ID, MONDAY, at, setpoint_c)

    assert _next(engine, at=time(13, 0))[HALL_ID] == (time(15, 0), "SETPOINT", 24)
