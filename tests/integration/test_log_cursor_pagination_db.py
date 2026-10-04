"""커서가 **SQL 까지 가는지**를 실 DB 로 재는 그물.

왜 실 DB 인가: 대역으로는 못 잡는 자리다. 저장소가 `after` 를 받아 놓고 쿼리에 안 실어도
      대역은 시그니처만 맞으면 통과한다 — 실제로 2026-08-05 까지 그 상태였고
      (`postgres_telemetry_repository` 주석이 *"조용히 버려진다"* 고 적어 뒀다) 어떤
      테스트도 안 잡았다. 어댑터에서 keyset 술어를 다시 걷어도 단위 그물은 초록이다.

로컬 Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from app.core.adapters.outbound.persistence.repositories.postgres_telemetry_repository import (
    PostgresTelemetryRepository,
)
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

STORE_ID = UUID("019700fc-0000-7000-8000-0000000000a1")
HUB_ID = UUID("019700fc-0000-7000-8000-0000000000b1")
ZONE_ID = UUID("019700fc-0000-7000-8000-0000000000d1")
NODE_ID = UUID("019700fc-0000-7000-8000-0000000000c1")
BASE = datetime(2026, 8, 5, 12, 0, tzinfo=timezone.utc)


@pytest.fixture()
def engine():
    engine = make_integration_engine(DB_URL)
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into stores (id, name, address, region, store_type, status)"
                " values (:id, '커서 매장', '주소', '지역', 'CAFE', 'ACTIVE')"
            ),
            {"id": str(STORE_ID)},
        )
        # 매장 로그는 리딩이 저장 순간 적은 존의 매장으로 거른다 — 존 없는 리딩은 안 나온다.
        conn.execute(
            text("insert into zones (id, store_id, name) values (:id, :store_id, '커서 홀')"),
            {"id": str(ZONE_ID), "store_id": str(STORE_ID)},
        )
        # 물건이 먼저다 — 대장(`devices`)에 없는 MAC 은 배치 줄을 못 만든다(20260813_0001).
        seed_devices(
            conn,
            (f"FC:{str(HUB_ID)[-8:]}", "HUB"),
            (f"FC:{str(NODE_ID)[-8:]}", "SENSOR_NODE"),
        )
        conn.execute(
            text(
                "insert into hubs (id, store_id, name, mac_address, firmware_version, status,"
                " last_seen_at) values (:id, :store_id, '커서 허브', :mac, '1.0.0', 'ONLINE', now())"
            ),
            {"id": str(HUB_ID), "store_id": str(STORE_ID), "mac": f"FC:{str(HUB_ID)[-8:]}"},
        )
        conn.execute(
            text(
                "insert into nodes (id, aircon_id, hub_id, mac_address, node_type,"
                " firmware_version, status, last_seen_at)"
                " values (:id, null, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE', now())"
            ),
            {"id": str(NODE_ID), "hub_id": str(HUB_ID), "mac": f"FC:{str(NODE_ID)[-8:]}"},
        )
        # 최신순으로 5건 — measured_at 이 1분씩 과거로 간다.
        for i in range(5):
            conn.execute(
                text(
                    "insert into sensor_readings (id, node_id, zone_id, temperature, humidity, measured_at)"
                    " values (:id, :node_id, :zone_id, :temp, 50, :measured_at)"
                ),
                {
                    "id": str(uuid4()),
                    "node_id": str(NODE_ID),
                    "zone_id": str(ZONE_ID),
                    "temp": 20 + i,
                    "measured_at": BASE - timedelta(minutes=i),
                },
            )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from sensor_readings where node_id = :id"), {"id": str(NODE_ID)})
        conn.execute(text("delete from nodes where id = :id"), {"id": str(NODE_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        # 배치 줄을 지운 뒤 대장 줄 — FK 방향이 그렇다.
        purge_devices(conn, f"FC:{str(HUB_ID)[-8:]}", f"FC:{str(NODE_ID)[-8:]}")
        conn.execute(text("delete from zones where id = :id"), {"id": str(ZONE_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _repo(engine) -> PostgresTelemetryRepository:
    return PostgresTelemetryRepository(engine)


def test_커서_없이_읽으면_최신부터다(engine):
    rows = _repo(engine).find_sensor_readings(str(STORE_ID), 2)

    assert len(rows) == 2
    assert rows[0].measured_at > rows[1].measured_at


def test_커서가_SQL_까지_가서_그_뒤부터_준다(engine):
    """이 그물의 존재 이유 — 어댑터가 `after` 를 버리면 여기서만 빨개진다."""
    repo = _repo(engine)
    first = repo.find_sensor_readings(str(STORE_ID), 2)
    after = (datetime.fromisoformat(first[-1].measured_at), first[-1].id)

    second = repo.find_sensor_readings(str(STORE_ID), 2, after)

    assert {r.id for r in first}.isdisjoint({r.id for r in second}), "페이지가 겹친다"
    assert second[0].measured_at < first[-1].measured_at


def test_끝까지_넘기면_다_읽고_멈춘다(engine):
    """다섯 건을 2건씩 넘겨 전부 읽는다 — 새거나 겹치면 개수가 안 맞는다."""
    repo = _repo(engine)
    seen: list[str] = []
    after = None
    for _ in range(10):  # 무한루프 방지 상한 — 뮤테이션이 멈춤으로 나타날 수 있다
        rows = (
            repo.find_sensor_readings(str(STORE_ID), 2)
            if after is None
            else repo.find_sensor_readings(str(STORE_ID), 2, after)
        )
        if not rows:
            break
        seen.extend(r.id for r in rows)
        after = (datetime.fromisoformat(rows[-1].measured_at), rows[-1].id)

    assert len(seen) == 5, f"5건인데 {len(seen)}건 읽었다"
    assert len(set(seen)) == 5, "같은 행을 두 번 읽었다"


def test_커서의_시각은_datetime_으로_풀려야_SQL_이_받는다(engine):
    """`temporal` 규격이 실제로 필요한지를 재는 자리.

    뷰의 `measured_at` 은 ISO **문자열**이라, 그것을 그대로 keyset 에 넘겨도 파이썬에서는
    아무 일도 안 난다 — 단위 그물이 이 차이를 못 본다(2026-08-05 뮤테이션으로 확인).
    실제로 터지는 곳은 SQL 이다: `timestamptz` 컬럼과 문자열을 튜플로 비교하려 든다.
    """
    from app.common.pagination import CursorCodec
    from app.common.error import DashboardErrorCode

    repo = _repo(engine)
    first = repo.find_sensor_readings(str(STORE_ID), 2)

    # `temporal` 을 안 준 규격 — 시각이 문자열로 남는다.
    문자열_코덱 = CursorCodec(
        fields=("measured_at", "id"),
        invalid=DashboardErrorCode.INVALID_DASHBOARD_LOG_CURSOR,
    )
    token = 문자열_코덱.encode(measured_at=first[-1].measured_at, id=first[-1].id)
    문자열_키 = 문자열_코덱.decode_key(token)
    assert isinstance(문자열_키[0], str), "이 그물의 전제 — temporal 없이는 문자열이다"

    with pytest.raises(Exception) as caught:
        repo.find_sensor_readings(str(STORE_ID), 2, 문자열_키)

    assert "timestamp" in str(caught.value).lower() or "operator" in str(caught.value).lower(), (
        f"SQL 이 문자열을 조용히 받아들였다 — temporal 규격이 무의미해진다: {caught.value}"
    )


def test_유즈케이스로_두_페이지를_넘긴다(engine):
    """**유즈케이스 → 저장소 관통**을 실 DB 로 잰다.

    앞의 그물들은 저장소를 직접 부른다 — 유즈케이스가 토큰을 어떻게 푸는지(그래서
    `temporal` 규격이 실제로 쓰이는지)는 그 경로를 타야만 드러난다. 실제로 센서 쪽
    `temporal` 을 지우는 뮤테이션이 이 그물 없이는 전부 통과했다(2026-08-05).
    """
    from app.core.application.device.queries.get_sensor_reading_logs_usecase import (
        GetSensorReadingLogsUsecase,
    )

    usecase = GetSensorReadingLogsUsecase(_repo(engine))

    first = usecase.execute(store_id=str(STORE_ID), limit=2, cursor=None)
    assert len(first.items) == 2
    assert first.next_cursor is not None

    second = usecase.execute(store_id=str(STORE_ID), limit=2, cursor=first.next_cursor)

    assert {i.id for i in first.items}.isdisjoint({i.id for i in second.items}), "페이지가 겹친다"
    assert second.items[0].measured_at < first.items[-1].measured_at
