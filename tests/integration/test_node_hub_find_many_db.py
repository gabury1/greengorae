"""`NodeRepository.find_many` · `HubRepository.find_many` — 묶음 하나의 노드와 허브를 한 문장으로 읽는다. 실 DB.

없는 id 는 조용히 빠지고, 빈 목록이면 빈 결과를 준다. 허브는 매장 경계를 `find` 와 같이 건다.
로컬 Postgres 가 없으면 skip.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from app.core.ports.repositories.store_scope import ANY_STORE
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

STORE_ID = UUID("019701ce-0000-7000-8000-0000001b0001")
HUB_A_ID = UUID("019701ce-0000-7000-8000-0000001b0002")
HUB_B_ID = UUID("019701ce-0000-7000-8000-0000001b0003")
HUB_A_MAC = "AA:12:00:00:00:01"
HUB_B_MAC = "AA:12:00:00:00:02"
NODE_A_ID = UUID("019701ce-0000-7000-8000-0000001b0004")
NODE_B_ID = UUID("019701ce-0000-7000-8000-0000001b0005")
NODE_A_MAC = "AA:12:00:00:01:01"
NODE_B_MAC = "AA:12:00:00:01:02"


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
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '묶음 조회 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        seed_devices(
            conn,
            (HUB_A_MAC, "HUB"),
            (HUB_B_MAC, "HUB"),
            (NODE_A_MAC, "SENSOR_NODE"),
            (NODE_B_MAC, "SENSOR_NODE"),
        )
        for hub_id, mac, store_id in ((HUB_A_ID, HUB_A_MAC, STORE_ID), (HUB_B_ID, HUB_B_MAC, None)):
            conn.execute(
                text(
                    """
                    insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                    values (:id, :store_id, :mac, :mac, '1.0.0', 'ONLINE')
                    """
                ),
                {"id": str(hub_id), "store_id": str(store_id) if store_id else None, "mac": mac},
            )
        for node_id, mac, hub_id in ((NODE_A_ID, NODE_A_MAC, HUB_A_ID), (NODE_B_ID, NODE_B_MAC, HUB_B_ID)):
            conn.execute(
                text(
                    """
                    insert into nodes (id, hub_id, mac_address, node_type, firmware_version, status)
                    values (:id, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                    """
                ),
                {"id": str(node_id), "hub_id": str(hub_id), "mac": mac},
            )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("delete from nodes where id in (:a, :b)"), {"a": str(NODE_A_ID), "b": str(NODE_B_ID)}
        )
        conn.execute(text("delete from hubs where id in (:a, :b)"), {"a": str(HUB_A_ID), "b": str(HUB_B_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})
        purge_devices(conn, HUB_A_MAC, HUB_B_MAC, NODE_A_MAC, NODE_B_MAC)


def test_node_find_many_reads_the_bundle_and_drops_unknown_ids(engine) -> None:
    repository = PostgresNodeRepository(sessionmaker(engine))

    found = repository.find_many([NODE_A_ID, uuid4(), NODE_B_ID])

    assert {node.id for node in found} == {NODE_A_ID, NODE_B_ID}
    assert {node.hub_id for node in found} == {HUB_A_ID, HUB_B_ID}
    assert repository.find_many([]) == []


def test_hub_find_many_reads_the_bundle_and_drops_unknown_ids(engine) -> None:
    repository = PostgresHubRepository(sessionmaker(engine))

    found = repository.find_many(store_id=ANY_STORE, hub_ids=[HUB_A_ID, uuid4(), HUB_B_ID])

    assert {hub.id for hub in found} == {HUB_A_ID, HUB_B_ID}
    assert {hub.mac_address for hub in found} == {HUB_A_MAC, HUB_B_MAC}
    assert repository.find_many(store_id=ANY_STORE, hub_ids=[]) == []


def test_hub_find_many_keeps_to_the_store_boundary(engine) -> None:
    repository = PostgresHubRepository(sessionmaker(engine))

    found = repository.find_many(store_id=STORE_ID, hub_ids=[HUB_A_ID, HUB_B_ID])

    assert [hub.id for hub in found] == [HUB_A_ID]
