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

from app.core.adapters.outbound.persistence.postgres_telemetry_repository import (
    PostgresTelemetryRepository,
)
from tests.integration.conftest import DB_URL, make_integration_engine

STORE_ID = UUID("019700fc-0000-7000-8000-0000000000a1")
HUB_ID = UUID("019700fc-0000-7000-8000-0000000000b1")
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
                    "insert into sensor_readings (id, node_id, temperature, humidity, measured_at)"
                    " values (:id, :node_id, :temp, 50, :measured_at)"
                ),
                {
                    "id": str(uuid4()),
                    "node_id": str(NODE_ID),
                    "temp": 20 + i,
                    "measured_at": BASE - timedelta(minutes=i),
                },
            )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from sensor_readings where node_id = :id"), {"id": str(NODE_ID)})
        conn.execute(text("delete from nodes where id = :id"), {"id": str(NODE_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _repo(engine) -> PostgresTelemetryRepository:
    return PostgresTelemetryRepository(engine)


def test_커서_없이_읽으면_최신부터다(engine):
    rows = _repo(engine).list_dashboard_sensor_reading_logs(str(STORE_ID), 2)

    assert len(rows) == 2
    assert rows[0].measured_at > rows[1].measured_at


def test_커서가_SQL_까지_가서_그_뒤부터_준다(engine):
    """이 그물의 존재 이유 — 어댑터가 `after` 를 버리면 여기서만 빨개진다."""
    repo = _repo(engine)
    first = repo.list_dashboard_sensor_reading_logs(str(STORE_ID), 2)
    after = (datetime.fromisoformat(first[-1].measured_at), first[-1].id)

    second = repo.list_dashboard_sensor_reading_logs(str(STORE_ID), 2, after)

    assert {r.id for r in first}.isdisjoint({r.id for r in second}), "페이지가 겹친다"
    assert second[0].measured_at < first[-1].measured_at


def test_끝까지_넘기면_다_읽고_멈춘다(engine):
    """다섯 건을 2건씩 넘겨 전부 읽는다 — 새거나 겹치면 개수가 안 맞는다."""
    repo = _repo(engine)
    seen: list[str] = []
    after = None
    for _ in range(10):  # 무한루프 방지 상한 — 뮤테이션이 멈춤으로 나타날 수 있다
        rows = (
            repo.list_dashboard_sensor_reading_logs(str(STORE_ID), 2)
            if after is None
            else repo.list_dashboard_sensor_reading_logs(str(STORE_ID), 2, after)
        )
        if not rows:
            break
        seen.extend(r.id for r in rows)
        after = (datetime.fromisoformat(rows[-1].measured_at), rows[-1].id)

    assert len(seen) == 5, f"5건인데 {len(seen)}건 읽었다"
    assert len(set(seen)) == 5, "같은 행을 두 번 읽었다"
