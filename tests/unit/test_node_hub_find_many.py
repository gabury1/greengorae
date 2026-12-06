"""`NodeRepository.find_many` · `HubRepository.find_many` — 묶음 하나의 노드와 허브를 조회 한 번으로 읽는 슬롯.

없는 id 는 조용히 빠지고, 빈 목록이면 빈 결과를 준다. 허브는 매장 경계를 `find` 와 같이 건다.
실 SQL 은 `tests/integration/test_node_hub_find_many_db.py` 가 잰다.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.ports.repositories.store_scope import ANY_STORE

NOW = datetime(2026, 11, 6, 3, 5, tzinfo=timezone.utc)


def _node(fake_repo, mac: str) -> Node:
    node = Node.provision(hub_id=uuid4(), mac_address=mac, node_type=NodeType.SENSOR_NODE, now=NOW)
    fake_repo.nodes[node.id] = node
    return node


def _hub(fake_repo, mac: str, store_id=None) -> Hub:
    hub = Hub.provision(mac_address=mac, now=NOW)
    hub.store_id = store_id
    fake_repo.hubs[hub.id] = hub
    return hub


def test_node_find_many_returns_the_stored_nodes_and_drops_unknown_ids(fake_repo, fake_node_repo) -> None:
    first = _node(fake_repo, "9E:1F:00:00:0D:01")
    second = _node(fake_repo, "9E:1F:00:00:0D:02")

    found = fake_node_repo.find_many([first.id, uuid4(), second.id])

    assert {node.id for node in found} == {first.id, second.id}


def test_node_find_many_with_no_ids_returns_nothing(fake_node_repo) -> None:
    assert fake_node_repo.find_many([]) == []


def test_hub_find_many_returns_the_stored_hubs_and_drops_unknown_ids(fake_repo, fake_hub_repo) -> None:
    first = _hub(fake_repo, "44:B1:76:17:0D:01")
    second = _hub(fake_repo, "44:B1:76:17:0D:02")

    found = fake_hub_repo.find_many(store_id=ANY_STORE, hub_ids=[first.id, uuid4(), second.id])

    assert {hub.id for hub in found} == {first.id, second.id}


def test_hub_find_many_with_no_ids_returns_nothing(fake_hub_repo) -> None:
    assert fake_hub_repo.find_many(store_id=ANY_STORE, hub_ids=[]) == []


def test_hub_find_many_keeps_to_the_store_boundary(fake_repo, fake_hub_repo) -> None:
    store_id = uuid4()
    inside = _hub(fake_repo, "44:B1:76:17:0D:03", store_id=store_id)
    outside = _hub(fake_repo, "44:B1:76:17:0D:04", store_id=uuid4())

    found = fake_hub_repo.find_many(store_id=store_id, hub_ids=[inside.id, outside.id])

    assert [hub.id for hub in found] == [inside.id]
