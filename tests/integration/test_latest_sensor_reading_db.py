"""최신 센서값 조회 다섯이 고르는 행 — 실 DB 통합 테스트.

다섯 조회는 「노드마다 최신 한 건 → 그중 최신」으로 고른다. 그 결과가 전체 이력에서 바로
고른 것과 같아야 한다 — 측정 시각 내림차순, 같은 시각이면 id 내림차순의 1위.

- 매장 대표값(목록 · 상세 · 앱 홈)은 매장 허브에 붙은 센서 노드 전부에서 고른다 — 에어컨에
  안 물린 노드도 들어간다.
- 에어컨별 값(존 목록 · 제어 상태)은 그 에어컨에 물린 센서 노드에서 고른다.
- IR 노드의 행은 어느 쪽에도 안 들어간다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.queries.postgres_control_aircon_queries import (
    PostgresControlAirconQueries,
)
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

STORE_ID = UUID("019701ce-0000-7000-8000-0000033b0a01")
HUB_ID = UUID("019701ce-0000-7000-8000-0000033b0b01")
AIRCON_TIED_ID = UUID("019701ce-0000-7000-8000-0000033b0d01")  # 센서 노드 둘의 최신이 같은 시각
AIRCON_SILENT_ID = UUID("019701ce-0000-7000-8000-0000033b0d02")  # 센서 노드는 있는데 이력이 없다
NODE_A_ID = UUID("019701ce-0000-7000-8000-0000033b0c01")
NODE_B_ID = UUID("019701ce-0000-7000-8000-0000033b0c02")
NODE_SILENT_ID = UUID("019701ce-0000-7000-8000-0000033b0c03")
NODE_UNPAIRED_ID = UUID("019701ce-0000-7000-8000-0000033b0c04")
NODE_IR_ID = UUID("019701ce-0000-7000-8000-0000033b0c05")

HUB_MAC = "33:B0:00:00:0B:01"
NODE_MACS = {
    NODE_A_ID: "33:B0:00:00:0C:01",
    NODE_B_ID: "33:B0:00:00:0C:02",
    NODE_SILENT_ID: "33:B0:00:00:0C:03",
    NODE_UNPAIRED_ID: "33:B0:00:00:0C:04",
    NODE_IR_ID: "33:B0:00:00:0C:05",
}

T0 = datetime(2026, 10, 19, 3, 0, tzinfo=timezone.utc)
T_LATEST = T0 + timedelta(minutes=10)


def _reading_id(n: int) -> UUID:
    return UUID(f"019701ce-0000-7000-8000-0000033b{n:04x}")


# (id, node, 온도, 측정 시각). 같은 시각에서는 id 가 큰 쪽이 이긴다.
READINGS = (
    (_reading_id(0xE001), NODE_A_ID, "21.00", T0),
    (_reading_id(0xE002), NODE_A_ID, "22.00", T_LATEST),
    (_reading_id(0xE004), NODE_B_ID, "23.00", T_LATEST),  # 에어컨 동률의 승자 — id 가 크다
    (_reading_id(0xE003), NODE_B_ID, "20.00", T0),
    # 매장 대표값의 동률: 에어컨에 안 물린 노드가 같은 시각에 더 큰 id 로 들어온다.
    (_reading_id(0xE005), NODE_UNPAIRED_ID, "24.00", T_LATEST),
    # IR 노드의 행은 더 늦어도 안 잡힌다.
    (_reading_id(0xE006), NODE_IR_ID, "30.00", T_LATEST + timedelta(minutes=5)),
)


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("delete from sensor_readings where node_id = any(:ids)"),
            {"ids": [str(node_id) for node_id in NODE_MACS]},
        )
        conn.execute(text("delete from nodes where hub_id = :hub_id"), {"hub_id": str(HUB_ID)})
        conn.execute(text("delete from aircons where store_id = :store_id"), {"store_id": str(STORE_ID)})
        conn.execute(text("delete from hubs where id = :hub_id"), {"hub_id": str(HUB_ID)})
        conn.execute(text("delete from stores where id = :store_id"), {"store_id": str(STORE_ID)})
        purge_devices(conn, HUB_MAC, *NODE_MACS.values())


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '최신값 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        seed_devices(
            conn,
            (HUB_MAC, "HUB"),
            *[
                (mac, "IR_NODE" if node_id == NODE_IR_ID else "SENSOR_NODE")
                for node_id, mac in NODE_MACS.items()
            ],
        )
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                values (:id, :store_id, '최신값 허브', :mac, '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(HUB_ID), "store_id": str(STORE_ID), "mac": HUB_MAC},
        )
        for aircon_id, name in ((AIRCON_TIED_ID, "가 동률"), (AIRCON_SILENT_ID, "나 조용")):
            conn.execute(
                text(
                    """
                    insert into aircons (id, store_id, name, brand, protocol, status)
                    values (:id, :store_id, :name, 'LG', 'IR', 'ACTIVE')
                    """
                ),
                {"id": str(aircon_id), "store_id": str(STORE_ID), "name": name},
            )
        # 한 에어컨에 센서 노드 둘 — 활성 유니크(`uq_nodes_active_aircon_type`)를 피해 하나는
        # OFFLINE 이다(교체 중인 모양). 리딩은 상태와 무관하게 잡힌다.
        for node_id, aircon_id, node_type, status in (
            (NODE_A_ID, AIRCON_TIED_ID, "SENSOR_NODE", "ONLINE"),
            (NODE_B_ID, AIRCON_TIED_ID, "SENSOR_NODE", "OFFLINE"),
            (NODE_SILENT_ID, AIRCON_SILENT_ID, "SENSOR_NODE", "ONLINE"),
            (NODE_UNPAIRED_ID, None, "SENSOR_NODE", "ONLINE"),
            (NODE_IR_ID, AIRCON_TIED_ID, "IR_NODE", "ONLINE"),
        ):
            conn.execute(
                text(
                    """
                    insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                    values (:id, :aircon_id, :hub_id, :mac, :node_type, '1.0.0', :status)
                    """
                ),
                {
                    "id": str(node_id),
                    "aircon_id": str(aircon_id) if aircon_id else None,
                    "hub_id": str(HUB_ID),
                    "mac": NODE_MACS[node_id],
                    "node_type": node_type,
                    "status": status,
                },
            )
        for reading_id, node_id, temperature, measured_at in READINGS:
            conn.execute(
                text(
                    """
                    insert into sensor_readings (id, node_id, temperature, measured_at)
                    values (:id, :node_id, :temperature, :measured_at)
                    """
                ),
                {
                    "id": str(reading_id),
                    "node_id": str(node_id),
                    "temperature": temperature,
                    "measured_at": measured_at,
                },
            )


@pytest.fixture()
def factory():
    engine = make_integration_engine(DB_URL, required_tables={"sensor_readings": ""})
    _cleanup(engine)
    _seed(engine)
    yield sessionmaker(engine)
    _cleanup(engine)
    engine.dispose()


def test_store_level_latest_takes_highest_id_among_ties_across_hub_sensor_nodes(factory):
    """매장 대표값 셋 — 허브의 센서 노드 전부에서, 같은 시각이면 id 가 큰 행. IR 노드는 빠진다."""
    queries = PostgresStoreQueries(factory)

    summary = next(s for s in queries.list_store_summaries() if s.id == str(STORE_ID))
    detail = queries.get_store_detail(str(STORE_ID))
    snapshot = queries.get_store_status_snapshot(str(STORE_ID))

    assert summary.latest_metric is not None
    assert summary.latest_metric.temperature_c == 24.0
    assert detail is not None and detail.latest_metric is not None
    assert detail.latest_metric.temperature_c == 24.0
    assert snapshot is not None
    assert snapshot.latest_temperature_c == 24.0
    assert snapshot.latest_sensor_seen_at == T_LATEST


def test_aircon_snapshots_take_highest_id_among_ties_and_keep_silent_aircon(factory):
    """에어컨별 스냅숏 — 물린 센서 노드에서 동률이면 id 가 큰 행, 이력 없는 에어컨은 빈 값으로 남는다."""
    snapshots = PostgresStoreQueries(factory).list_store_aircon_snapshots(str(STORE_ID))

    assert [(s.aircon_id, s.latest_temperature_c, s.latest_sensor_seen_at) for s in snapshots] == [
        (str(AIRCON_TIED_ID), 23.0, T_LATEST),
        (str(AIRCON_SILENT_ID), None, None),
    ]


def test_aircon_temperatures_take_highest_id_among_ties_and_drop_silent_aircon(factory):
    """제어 상태의 에어컨 온도 — 동률이면 id 가 큰 행, 이력 없는 에어컨은 목록에서 빠진다."""
    temperatures = PostgresControlAirconQueries(factory).get_store_aircon_temperatures(str(STORE_ID))

    assert [(t.aircon_name, t.temperature_c, t.measured_at) for t in temperatures] == [
        ("가 동률", 23.0, T_LATEST),
    ]
