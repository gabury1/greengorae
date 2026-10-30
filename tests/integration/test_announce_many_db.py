"""저장 워커의 묶음 저장소 메서드 — 실 Postgres.

허브 · 노드 `announce_many`, 리딩 `create_many`, 대장 · 에어컨 `find_all` 필터가 한 문장으로
단건과 같은 결과를 내는지 본다. 로컬 Postgres 가 없으면 skip. 가드 계약은
`tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.repositories.postgres_aircon_repository import (
    PostgresAirconRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_device_repository import (
    PostgresDeviceRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_telemetry_repository import (
    PostgresTelemetryRepository,
)
from app.core.domain.models import SensorReading
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.repositories.store_scope import ANY_STORE
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

NOW = datetime(2026, 10, 30, 3, 0, tzinfo=UTC)
STORE_ID = UUID("019a3000-0000-7000-8000-0000000000a1")
AIRCON_IDS = (UUID("019a3000-0000-7000-8000-0000000000e1"), UUID("019a3000-0000-7000-8000-0000000000e2"))
HUB_MACS = ("9E:1F:00:00:06:01", "9E:1F:00:00:06:02", "9E:1F:00:00:06:03")
NODE_MACS = tuple(f"9E:1F:00:00:06:1{i}" for i in range(5))


@pytest.fixture()
def engine():
    engine = make_integration_engine(DB_URL, required_tables={"sensor_readings": "", "devices": ""})
    _cleanup(engine)
    with engine.begin() as conn:
        seed_devices(conn, *((mac, "HUB") for mac in HUB_MACS), *((mac, "SENSOR_NODE") for mac in NODE_MACS))
        conn.execute(
            text(
                "insert into stores (id, name, address, region, store_type, status) "
                "values (:id, '묶음 매장', '주소', '지역', 'CAFE', 'ACTIVE')"
            ),
            {"id": str(STORE_ID)},
        )
        for i, aircon_id in enumerate(AIRCON_IDS):
            conn.execute(
                text(
                    "insert into aircons (id, store_id, name, brand, protocol) "
                    "values (:id, :store_id, :name, 'LG', 'IR')"
                ),
                {"id": str(aircon_id), "store_id": str(STORE_ID), "name": f"에어컨 {i}"},
            )
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "delete from sensor_readings where node_id in "
                "(select id from nodes where mac_address = any(:macs))"
            ),
            {"macs": list(NODE_MACS)},
        )
        conn.execute(text("delete from nodes where mac_address = any(:macs)"), {"macs": list(NODE_MACS)})
        conn.execute(text("delete from hubs where mac_address = any(:macs)"), {"macs": list(HUB_MACS)})
        conn.execute(text("delete from aircons where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from control_policies where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})
        purge_devices(conn, *HUB_MACS, *NODE_MACS)


def _hubs() -> list[Hub]:
    return [Hub.provision(mac_address=mac, now=NOW) for mac in HUB_MACS]


def test_hubs_and_nodes_are_announced_in_one_go_and_seen_again(engine):
    hub_repo, node_repo = (
        PostgresHubRepository(sessionmaker(engine)),
        PostgresNodeRepository(sessionmaker(engine)),
    )

    hubs = hub_repo.announce_many(_hubs())
    first = hubs[HUB_MACS[0]]
    nodes = node_repo.announce_many(
        [
            Node.provision(hub_id=first.id, mac_address=mac, node_type=NodeType.SENSOR_NODE, now=NOW)
            for mac in NODE_MACS
        ]
    )

    assert set(hubs) == set(HUB_MACS)
    assert set(nodes) == set(NODE_MACS)
    with engine.connect() as conn:
        seen_before = conn.execute(
            text("select last_seen_at from hubs where mac_address = :mac"), {"mac": HUB_MACS[0]}
        ).scalar_one()

    # 운영자가 바꾼 이름 · 매장은 하트비트가 되쓰지 않는다(단건 `announce` 의 NOTE).
    with engine.begin() as conn:
        conn.execute(
            text("update hubs set name = '홀 허브', store_id = :store_id where mac_address = :mac"),
            {"store_id": str(STORE_ID), "mac": HUB_MACS[0]},
        )

    # 다시 알리면 새 행 없이 그 행이 갱신된다 — `id` 는 처음 넣은 것 그대로다.
    again = hub_repo.announce_many(_hubs())
    assert again[HUB_MACS[0]].id == first.id
    with engine.connect() as conn:
        count = conn.execute(
            text("select count(*) from hubs where mac_address = any(:macs)"), {"macs": list(HUB_MACS)}
        ).scalar_one()
        seen_after = conn.execute(
            text("select last_seen_at from hubs where mac_address = :mac"), {"mac": HUB_MACS[0]}
        ).scalar_one()
    assert count == 3
    assert seen_after >= seen_before
    assert (again[HUB_MACS[0]].name, again[HUB_MACS[0]].store_id) == ("홀 허브", STORE_ID)


def test_node_owned_by_another_hub_is_left_out_of_the_result(engine):
    hub_repo, node_repo = (
        PostgresHubRepository(sessionmaker(engine)),
        PostgresNodeRepository(sessionmaker(engine)),
    )
    hubs = hub_repo.announce_many(_hubs())
    owner, other = hubs[HUB_MACS[0]], hubs[HUB_MACS[1]]
    node_repo.announce_many(
        [Node.provision(hub_id=owner.id, mac_address=NODE_MACS[0], node_type=NodeType.SENSOR_NODE, now=NOW)]
    )

    result = node_repo.announce_many(
        [
            Node.provision(
                hub_id=other.id, mac_address=NODE_MACS[0], node_type=NodeType.SENSOR_NODE, now=NOW
            ),
            Node.provision(
                hub_id=other.id, mac_address=NODE_MACS[1], node_type=NodeType.SENSOR_NODE, now=NOW
            ),
        ]
    )

    # 단건 `announce` 의 None 과 같다 — 소속을 안 바꿨고 결과에 없다. 새 MAC 은 들어간다.
    assert set(result) == {NODE_MACS[1]}
    with engine.connect() as conn:
        hub_of = conn.execute(
            text("select hub_id from nodes where mac_address = :mac"), {"mac": NODE_MACS[0]}
        ).scalar_one()
    assert hub_of == owner.id


def test_readings_are_written_in_one_statement_and_counted(engine):
    hub = PostgresHubRepository(sessionmaker(engine)).announce_many(_hubs())[HUB_MACS[0]]
    node = PostgresNodeRepository(sessionmaker(engine)).announce_many(
        [Node.provision(hub_id=hub.id, mac_address=NODE_MACS[0], node_type=NodeType.SENSOR_NODE, now=NOW)]
    )[NODE_MACS[0]]
    readings = [
        SensorReading.record(
            node_id=node.id,
            temperature=24.0 + i,
            humidity=40.0,
            measured_at=NOW + timedelta(minutes=5 * i),
            now=NOW,
        )
        for i in range(3)
    ]

    telemetry = PostgresTelemetryRepository(engine)
    assert telemetry.create_many(readings) == 3
    assert telemetry.create_many([]) == 0
    with engine.connect() as conn:
        stored = conn.execute(
            text("select count(*) from sensor_readings where node_id = :id"), {"id": str(node.id)}
        ).scalar_one()
    assert stored == 3


def test_find_all_filters_return_only_the_asked_keys(engine):
    devices = PostgresDeviceRepository(sessionmaker(engine)).find_all(
        mac_addresses=[MacAddress(value=HUB_MACS[0]), MacAddress(value=NODE_MACS[0])]
    )
    assert {d.mac_address.value for d in devices} == {HUB_MACS[0], NODE_MACS[0]}
    assert PostgresDeviceRepository(sessionmaker(engine)).find_all(mac_addresses=[]) == []

    aircons = PostgresAirconRepository(sessionmaker(engine)).find_all(store_id=ANY_STORE, ids=[AIRCON_IDS[0]])
    assert [a.id for a in aircons] == [AIRCON_IDS[0]]
    assert PostgresAirconRepository(sessionmaker(engine)).find_all(store_id=ANY_STORE, ids=[]) == []


def test_a_batch_of_200_reports_costs_five_statements(engine):
    """대장 한 번 · 허브 한 번 · 노드 한 번 · 에어컨 한 번 · 리딩 한 번 — 보고 수와 상관없다."""
    from sqlalchemy import event

    from app.common.config import Settings
    from app.core.ports.contracts.sensor_report import SensorReport
    from app.entrypoints.store_worker.build import build
    from tests.conftest import FakeMessageQueue

    service = build(Settings(database_url=DB_URL), FakeMessageQueue()).usecase.report_service
    reports = [
        SensorReport.from_mqtt_payload(
            HUB_MACS[0],
            {
                "node_id": NODE_MACS[i % 5],
                "node_type": "sensor",
                "temperature": 20.0 + i % 7,
                "humidity": 40.0,
            },
        )
        for i in range(200)
    ]
    # 첫 묶음이 허브 · 노드를 세운다. 그 뒤 허브를 매장에, 노드를 에어컨에 붙여 존 풀이까지 타게 한다.
    service.process_reports(reports[:5], now=NOW)
    with engine.begin() as conn:
        conn.execute(
            text("update hubs set store_id = :store_id where mac_address = :mac"),
            {"store_id": str(STORE_ID), "mac": HUB_MACS[0]},
        )
        # 에어컨 하나에 센서 하나다(`uq_nodes_active_aircon_type`)
        for mac, aircon_id in zip(NODE_MACS[:2], AIRCON_IDS, strict=True):
            conn.execute(
                text("update nodes set aircon_id = :aircon_id where mac_address = :mac"),
                {"aircon_id": str(aircon_id), "mac": mac},
            )

    statements: list[str] = []
    listened = service.telemetry_repository.engine

    def count(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.split()[0].upper())

    event.listen(listened, "before_cursor_execute", count)
    try:
        inserted = service.process_reports(reports, now=NOW)
    finally:
        event.remove(listened, "before_cursor_execute", count)

    # 앞 다섯은 첫 묶음에서 이미 넣었다 — 같은 (노드, 측정 시각)이라 리딩 문장이 버린다
    assert inserted == 195
    assert statements == ["SELECT", "INSERT", "INSERT", "SELECT", "INSERT"]
