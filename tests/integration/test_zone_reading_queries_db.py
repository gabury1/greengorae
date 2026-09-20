"""S4 C3 — `ZoneReadingQueries` 의 Postgres 구현.

규칙 판정(발사기·존 목록)의 재료다. 여기서 못박는 것은 넷이다.

1. **매장 단위 일괄** — 존마다 묻지 않고 한 문장으로 낸다.
2. **배정 구역이 없는 에어컨은 안 낸다** — 규칙 판정과 무관하다.
3. **`measured_at` 이 실린다** — 신선도 판정의 재료다.
4. **같은 에어컨에 SENSOR_NODE 가 중복돼도 최신 리딩 하나만 낸다**(LATERAL 선례와 같은
   보장, `postgres_store_queries.list_store_aircon_snapshots` 와 같은 근거).

로컬 Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip. 가드 계약은
`tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.queries.postgres_zone_reading_queries import (
    PostgresZoneReadingQueries,
)
from tests.integration.conftest import DB_URL, make_integration_engine, seed_devices

STORE_ID = UUID("019701aa-0000-7000-8000-0000000000f2")
HUB_ID = UUID("019701aa-0000-7000-8000-0000000000f3")
ZONE_ID = UUID("019701aa-0000-7000-8000-0000000000f4")  # 에어컨1만 여기 걸린다
AIRCON_1_ID = UUID("019701aa-0000-7000-8000-0000000000f5")  # 배정 · 리딩 있음
AIRCON_2_ID = UUID("019701aa-0000-7000-8000-0000000000f6")  # 미배정 — 규칙 판정과 무관
NODE_1_ID = UUID("019701aa-0000-7000-8000-0000000000f7")
NODE_2_ID = UUID("019701aa-0000-7000-8000-0000000000f8")


def _make_engine():
    return make_integration_engine(DB_URL)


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
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, 'S4C3 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        seed_devices(conn, (f"94:{str(HUB_ID)[-8:]}", "HUB"))
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status, last_seen_at)
                values (:id, :store_id, 'S4C3 허브', :mac, '1.0.0', 'ONLINE', now())
                """
            ),
            {"id": str(HUB_ID), "store_id": str(STORE_ID), "mac": f"94:{str(HUB_ID)[-8:]}"},
        )
        conn.execute(
            text(
                """
                insert into zones (id, store_id, name, status)
                values (:id, :store_id, 'S4C3 존', 'ACTIVE')
                """
            ),
            {"id": str(ZONE_ID), "store_id": str(STORE_ID)},
        )
        for aircon_id, name, zone_id in (
            (AIRCON_1_ID, "배정 에어컨", ZONE_ID),
            (AIRCON_2_ID, "미배정 에어컨", None),
        ):
            conn.execute(
                text(
                    """
                    insert into aircons (id, store_id, zone_id, name, brand, protocol, rated_kw, status)
                    values (:id, :store_id, :zone_id, :name, 'WINIA', 'TCL112AC', 2.5, 'ACTIVE')
                    """
                ),
                {
                    "id": str(aircon_id),
                    "store_id": str(STORE_ID),
                    "zone_id": str(zone_id) if zone_id else None,
                    "name": name,
                },
            )
        for node_id, aircon_id in ((NODE_1_ID, AIRCON_1_ID), (NODE_2_ID, AIRCON_2_ID)):
            seed_devices(conn, (f"94:{str(node_id)[-8:]}", "SENSOR_NODE"))
            conn.execute(
                text(
                    """
                    insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status, last_seen_at)
                    values (:id, :aircon_id, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE', now())
                    """
                ),
                {
                    "id": str(node_id),
                    "aircon_id": str(aircon_id),
                    "hub_id": str(HUB_ID),
                    "mac": f"94:{str(node_id)[-8:]}",
                },
            )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "delete from sensor_readings where node_id in (select id from nodes where hub_id = :hub_id)"
            ),
            {"hub_id": str(HUB_ID)},
        )
        conn.execute(text("delete from nodes where hub_id = :hub_id"), {"hub_id": str(HUB_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        conn.execute(
            text(
                """
                delete from devices d
                where d.mac_address like '94:%'
                  and not exists (select 1 from hubs h where h.mac_address = d.mac_address)
                  and not exists (select 1 from nodes n where n.mac_address = d.mac_address)
                """
            )
        )
        conn.execute(text("delete from aircons where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from zones where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _insert_reading(engine, node_id: UUID, temperature: float, minutes_ago: int = 1) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into sensor_readings (id, node_id, temperature, humidity, measured_at)
                values (:id, :node_id, :temperature, 50.0, now() - make_interval(mins => :minutes_ago))
                """
            ),
            {
                "id": str(uuid4()),
                "node_id": str(node_id),
                "temperature": temperature,
                "minutes_ago": minutes_ago,
            },
        )


def test_매장_단위로_배정_구역이_있는_에어컨만_낸다(engine):
    _insert_reading(engine, NODE_1_ID, temperature=24.5, minutes_ago=2)
    _insert_reading(engine, NODE_2_ID, temperature=30.0, minutes_ago=1)

    readings = PostgresZoneReadingQueries(sessionmaker(_make_engine())).find_latest_readings_by_store(
        STORE_ID
    )

    assert [(r.aircon_id, r.zone_id, r.latest_temperature_c) for r in readings] == [
        (str(AIRCON_1_ID), str(ZONE_ID), 24.5)
    ]


def test_measured_at이_실린다(engine):
    _insert_reading(engine, NODE_1_ID, temperature=24.5, minutes_ago=2)

    readings = PostgresZoneReadingQueries(sessionmaker(_make_engine())).find_latest_readings_by_store(
        STORE_ID
    )

    assert readings[0].latest_sensor_seen_at is not None


def test_리딩이_없어도_배정_에어컨은_낸다(engine):
    readings = PostgresZoneReadingQueries(sessionmaker(_make_engine())).find_latest_readings_by_store(
        STORE_ID
    )

    assert readings[0].latest_temperature_c is None
    assert readings[0].zone_id == str(ZONE_ID)


def test_중복_SENSOR_NODE여도_최신_리딩_하나만_낸다(engine):
    duplicate_node_id = uuid4()
    with engine.begin() as conn:
        seed_devices(conn, (f"94:{str(duplicate_node_id)[-8:]}", "SENSOR_NODE"))
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status, last_seen_at)
                values (:id, :aircon_id, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'OFFLINE', now())
                """
            ),
            {
                "id": str(duplicate_node_id),
                "aircon_id": str(AIRCON_1_ID),
                "hub_id": str(HUB_ID),
                "mac": f"94:{str(duplicate_node_id)[-8:]}",
            },
        )
    _insert_reading(engine, duplicate_node_id, temperature=20.0, minutes_ago=30)
    _insert_reading(engine, NODE_1_ID, temperature=26.5, minutes_ago=1)

    readings = PostgresZoneReadingQueries(sessionmaker(_make_engine())).find_latest_readings_by_store(
        STORE_ID
    )

    assert [r.latest_temperature_c for r in readings] == [26.5]
