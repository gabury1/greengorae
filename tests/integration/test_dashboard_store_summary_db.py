"""BE5/BE7 — 매장 목록 summaries 통합 테스트.

BE5: 매장별 최신 sensor_reading을 latest_metric으로 채운다.
     리딩 소속 판정은 '매장 소속 허브의 노드' 경로 — nodes.aircon_id는 nullable이라
     (페어링 전 노드도 리포트함) aircon 경로로는 누락이 생긴다.
BE7: ONLINE이어도 last_seen_at이 임계보다 오래되면 online 카운트에서 제외.
     임계는 장비별 — 노드: 센서 리포트 주기 기준(기본 90초),
     허브: heartbeat(hub_status) 주기 기준(기본 900초).

로컬 Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries

from tests.integration.conftest import make_integration_engine, purge_devices, seed_devices


from tests.integration.conftest import DB_URL

STORE_WITH_READINGS_ID = UUID("019700ff-0000-7000-8000-0000000000a5")
STORE_WITHOUT_READINGS_ID = UUID("019700ff-0000-7000-8000-0000000000a6")
HUB_ID = UUID("019700ff-0000-7000-8000-0000000000b5")
SENSOR_NODE_ID = UUID("019700ff-0000-7000-8000-0000000000c5")


def _make_engine():
    return make_integration_engine(DB_URL)


def _store_queries() -> PostgresStoreQueries:
    return PostgresStoreQueries(sessionmaker(_make_engine()))


@pytest.fixture()
def engine():
    engine = _make_engine()
    _cleanup(engine)
    _seed_base(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _seed_base(engine) -> None:
    with engine.begin() as conn:
        for store_id, name in (
            (STORE_WITH_READINGS_ID, "BE5 리딩 있는 매장"),
            (STORE_WITHOUT_READINGS_ID, "BE5 리딩 없는 매장"),
        ):
            conn.execute(
                text(
                    """
                    insert into stores (id, name, address, region, store_type, status)
                    values (:id, :name, '주소', '지역', 'CAFE', 'ACTIVE')
                    """
                ),
                {"id": str(store_id), "name": name},
            )
        # 물건이 먼저다 — 대장(`devices`)에 없는 MAC 은 배치 줄을 못 만든다(20260813_0001).
        seed_devices(
            conn,
            (f"B5:{str(HUB_ID)[-8:]}", "HUB"),
            (f"B5:{str(SENSOR_NODE_ID)[-8:]}", "SENSOR_NODE"),
        )
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status, last_seen_at)
                values (:id, :store_id, 'BE5 허브', :mac, '1.0.0', 'ONLINE', now())
                """
            ),
            {"id": str(HUB_ID), "store_id": str(STORE_WITH_READINGS_ID), "mac": f"B5:{str(HUB_ID)[-8:]}"},
        )
        # 에어컨 미페어링 센서 노드 — aircon 경로 조인이면 리딩이 누락된다
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status, last_seen_at)
                values (:id, null, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE', now())
                """
            ),
            {"id": str(SENSOR_NODE_ID), "hub_id": str(HUB_ID), "mac": f"B5:{str(SENSOR_NODE_ID)[-8:]}"},
        )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from sensor_readings where node_id = :id"), {"id": str(SENSOR_NODE_ID)})
        conn.execute(text("delete from nodes where id = :id"), {"id": str(SENSOR_NODE_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        # 배치 줄을 지운 뒤 대장 줄 — FK 방향이 그렇다.
        purge_devices(conn, f"B5:{str(HUB_ID)[-8:]}", f"B5:{str(SENSOR_NODE_ID)[-8:]}")
        for store_id in (STORE_WITH_READINGS_ID, STORE_WITHOUT_READINGS_ID):
            conn.execute(text("delete from stores where id = :id"), {"id": str(store_id)})


def _insert_reading(
    engine,
    temperature: float,
    humidity: float,
    minutes_ago: int,
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into sensor_readings (id, node_id, temperature, humidity, measured_at)
                values (:id, :node_id, :temperature, :humidity, now() - make_interval(mins => :minutes_ago))
                """
            ),
            {
                "id": str(uuid4()),
                "node_id": str(SENSOR_NODE_ID),
                "temperature": temperature,
                "humidity": humidity,
                "minutes_ago": minutes_ago,
            },
        )


def _summary_by_id(summaries, store_id: UUID):
    return next(s for s in summaries if s.id == str(store_id))


def test_store_summaries_fill_latest_metric_from_latest_reading(engine):
    queries = _store_queries()
    _insert_reading(engine, temperature=27.0, humidity=70.0, minutes_ago=10)
    _insert_reading(engine, temperature=24.5, humidity=51.0, minutes_ago=1)

    summaries = queries.list_store_summaries()

    with_readings = _summary_by_id(summaries, STORE_WITH_READINGS_ID)
    assert with_readings.latest_metric is not None
    assert with_readings.latest_metric.temperature_c == 24.5
    assert with_readings.latest_metric.humidity_percent == 51.0
    assert with_readings.latest_metric.measured_at is not None


def test_store_summaries_latest_metric_is_null_without_readings(engine):
    queries = _store_queries()

    summaries = queries.list_store_summaries()

    without_readings = _summary_by_id(summaries, STORE_WITHOUT_READINGS_ID)
    assert without_readings.latest_metric is None


def test_store_detail_fills_latest_metric_from_latest_reading(engine):
    """B-b: 매장 상세도 목록과 동일하게 최신 리딩을 latest_metric으로 채운다."""
    queries = _store_queries()
    _insert_reading(engine, temperature=27.0, humidity=70.0, minutes_ago=10)
    _insert_reading(engine, temperature=24.5, humidity=51.0, minutes_ago=1)

    detail = queries.get_store_detail(str(STORE_WITH_READINGS_ID))

    assert detail is not None
    assert detail.latest_metric is not None
    assert detail.latest_metric.temperature_c == 24.5
    assert detail.latest_metric.humidity_percent == 51.0
    assert detail.latest_metric.measured_at is not None


def test_store_detail_latest_metric_is_null_without_readings(engine):
    queries = _store_queries()

    detail = queries.get_store_detail(str(STORE_WITHOUT_READINGS_ID))

    assert detail is not None
    assert detail.latest_metric is None


def test_store_summaries_exclude_stale_hub_from_online_count(engine):
    """BE7: ONLINE 상태라도 last_seen이 허브 임계(heartbeat 기준 900초)보다 오래되면 online 카운트 제외."""
    queries = _store_queries()
    with engine.begin() as conn:
        conn.execute(
            text("update hubs set last_seen_at = now() - interval '20 minutes' where id = :id"),
            {"id": str(HUB_ID)},
        )

    summaries = queries.list_store_summaries()

    summary = _summary_by_id(summaries, STORE_WITH_READINGS_ID)
    assert summary.devices.total_hub_count == 1
    assert summary.devices.online_hub_count == 0


def test_store_summaries_count_recently_seen_hub_as_online(engine):
    queries = _store_queries()

    summaries = queries.list_store_summaries()

    summary = _summary_by_id(summaries, STORE_WITH_READINGS_ID)
    assert summary.devices.online_hub_count == 1


def test_store_summaries_keep_hub_online_within_heartbeat_threshold(engine):
    """heartbeat 1회 유실(마지막 수신 2분 전) 정도로는 허브 online 카운트에서 빠지지 않는다."""
    queries = _store_queries()
    with engine.begin() as conn:
        conn.execute(
            text("update hubs set last_seen_at = now() - interval '2 minutes' where id = :id"),
            {"id": str(HUB_ID)},
        )

    summaries = queries.list_store_summaries()

    summary = _summary_by_id(summaries, STORE_WITH_READINGS_ID)
    assert summary.devices.online_hub_count == 1
