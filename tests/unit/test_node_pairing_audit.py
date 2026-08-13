"""노드를 붙이고 떼는 것이 **누가 했는지**를 남기는지 재는 그물.

되돌릴 수 있는 일이지만 **현장 배선이 바뀐다** — 어느 센서가 어느 에어컨을 재는지가
달라지므로, 나중에 "이 에어컨이 왜 저 노드를 보고 있나" 를 물으면 답이 있어야 한다.

전에는 `node_paired` 가 **도메인 서비스**에 있어서 행위자를 못 실었고(도메인은 세션을
모른다) `unpair` 는 감사가 아예 없었다. 허브에서 같은 병을 고친 것과 같은 처방이다.
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_dashboard_admin_session
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.values.node_pairing import NodePairing
from tests.conftest import make_aircon, make_hub, make_node

ADMIN = DashboardSession(member_id="admin-31", email="a@b.c", is_platform_admin=True)


def audit_records(caplog, event: str) -> list:
    return [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == event]


@pytest.fixture
def scene(fake_repo, fake_store_queries):
    """한 매장에 에어컨 하나와 미배정 센서 노드 하나."""
    store_id = uuid4()
    fake_store_queries.stores.add(store_id)
    hub = make_hub(store_id=store_id)
    fake_repo.hubs[hub.id] = hub
    aircon = make_aircon(store_id)
    fake_repo.aircons[aircon.id] = aircon
    node = make_node(hub.id, aircon_id=None, node_type="SENSOR_NODE", mac_address="11:22:33:44:55:01")
    fake_repo.nodes[node.id] = node
    return store_id, aircon, node


def test_페어링이_행위자와_대상을_남긴다(scene, pair_nodes_with_aircon_usecase, caplog):
    _, aircon, node = scene

    with caplog.at_level("INFO"):
        pair_nodes_with_aircon_usecase.execute(
            admin=ADMIN,
            aircon_id=aircon.id,
            pairings=[NodePairing(node_type="SENSOR_NODE", node_id=node.id)],
        )

    records = audit_records(caplog, "node_paired")
    assert len(records) == 1, "감사가 한 줄이 아니다(서비스에도 남고 있나)"
    payload = records[0]._obs["payload"]
    assert payload["member_id"] == ADMIN.member_id, f"행위자가 없다 (payload={payload})"
    assert payload["aircon_id"] == str(aircon.id)
    assert payload["node_id"] == str(node.id)


def test_해제가_행위자와_대상을_남긴다(
    scene, pair_nodes_with_aircon_usecase, unpair_node_from_aircon_usecase, caplog
):
    _, aircon, node = scene
    pair_nodes_with_aircon_usecase.execute(
        admin=ADMIN,
        aircon_id=aircon.id,
        pairings=[NodePairing(node_type="SENSOR_NODE", node_id=node.id)],
    )
    caplog.clear()

    with caplog.at_level("INFO"):
        unpair_node_from_aircon_usecase.execute(admin=ADMIN, node_id=node.id, aircon_id=aircon.id)

    records = audit_records(caplog, "node_unpaired")
    assert len(records) == 1
    payload = records[0]._obs["payload"]
    assert payload["member_id"] == ADMIN.member_id
    assert payload["node_id"] == str(node.id)


def test_배치는_붙인_수만큼_남긴다(scene, pair_nodes_with_aircon_usecase, fake_repo, caplog):
    """한 요청이 여러 노드를 붙이면 감사도 그 수만큼 — 한 줄로 뭉치면 무엇이 붙었는지 사라진다."""
    store_id, aircon, sensor = scene
    ir = make_node(sensor.hub_id, aircon_id=None, node_type="IR_NODE", mac_address="11:22:33:44:55:02")
    fake_repo.nodes[ir.id] = ir

    with caplog.at_level("INFO"):
        pair_nodes_with_aircon_usecase.execute(
            admin=ADMIN,
            aircon_id=aircon.id,
            pairings=[
                NodePairing(node_type="SENSOR_NODE", node_id=sensor.id),
                NodePairing(node_type="IR_NODE", node_id=ir.id),
            ],
        )

    assert len(audit_records(caplog, "node_paired")) == 2


def test_라우터가_세션을_유즈케이스까지_넘긴다(scene, pair_nodes_with_aircon_usecase, caplog):
    store_id, aircon, node = scene

    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = SimpleNamespace(pair_nodes_with_aircon_usecase=pair_nodes_with_aircon_usecase)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: ADMIN
    client = TestClient(app, raise_server_exceptions=False)

    with caplog.at_level("INFO"):
        response = client.patch(
            f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}/nodes",
            json={"nodes": [{"node_type": "SENSOR_NODE", "node_id": str(node.id)}]},
        )

    assert response.status_code == 200, response.text[:200]
    records = audit_records(caplog, "node_paired")
    assert len(records) == 1, "라우트를 지났는데 감사가 안 남았다"
    assert records[0]._obs["payload"]["member_id"] == ADMIN.member_id
