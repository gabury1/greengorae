"""허브 할당·해제 감사가 **누가 했는지**를 남기는지 재는 그물.

왜 재나: 감사는 있었지만 payload 가 `store_id`·`hub_id`·`hub_mac` 뿐이라 행위자가 없었다.
      그리고 그 감사가 **도메인 서비스**(`hub_service`)에 있어서 구조적으로 못 실었다 —
      도메인은 세션을 몰라야 한다. 감사를 유즈케이스로 올려야 풀리는 문제였다.

NOTE 라우터 관통까지 함께 잰다. `tests/wire/` 는 유즈케이스를 stub 으로 갈아끼우므로
   라우터가 세션을 안 넘겨도 그쪽은 초록으로 남는다.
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
from tests.conftest import make_hub

ADMIN = DashboardSession(member_id="admin-55", email="a@b.c", is_platform_admin=True)


def audit_records(caplog, event: str) -> list:
    return [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == event]


@pytest.fixture
def unassigned_hub(fake_repo, fake_store_queries):
    """공장 등록만 된(매장 미배정) 허브 하나와 그것을 받을 매장."""
    store_id = uuid4()
    fake_store_queries.stores.add(store_id)
    hub = make_hub(store_id=None, mac_address="AA:BB:CC:DD:EE:00")
    fake_repo.hubs[hub.id] = hub
    fake_repo._hub_mac_index[hub.mac_address] = hub.id
    return store_id, hub


def test_할당이_행위자를_남긴다(unassigned_hub, assign_hub_usecase, caplog):
    store_id, hub = unassigned_hub

    with caplog.at_level("INFO"):
        assign_hub_usecase.execute(ADMIN, hub.mac_address, store_id, "카운터 허브")

    records = audit_records(caplog, "hub_registered")
    assert len(records) == 1, "감사가 한 줄이 아니다(서비스에도 남고 있나)"
    payload = records[0]._obs["payload"]
    assert payload["member_id"] == ADMIN.member_id, f"행위자가 없다 (payload={payload})"
    assert payload["hub_id"] == str(hub.id)
    assert payload["hub_mac"] == hub.mac_address


def test_해제가_행위자와_딸려_해제된_노드_수를_남긴다(
    unassigned_hub, assign_hub_usecase, unassign_hub_usecase, caplog
):
    store_id, hub = unassigned_hub
    assign_hub_usecase.execute(ADMIN, hub.mac_address, store_id, "카운터 허브")
    caplog.clear()

    with caplog.at_level("INFO"):
        unassign_hub_usecase.execute(ADMIN, hub.id, store_id)

    records = audit_records(caplog, "hub_unregistered")
    assert len(records) == 1
    payload = records[0]._obs["payload"]
    assert payload["member_id"] == ADMIN.member_id
    # 허브 해제는 하위 노드 매핑 해제를 동반한다 — 몇 개가 딸려 풀렸는지가 사건의 크기다.
    assert payload["unpaired_nodes"] == 0
    # MAC 은 해제 뒤에는 이 매장 술어로 못 찾는 값이라 해제가 함께 돌려준다. 그 칸이
    # 끊기면 감사에 "어느 상자였나" 가 사라진다.
    assert payload["hub_mac"] == hub.mac_address


def test_라우터가_세션을_유즈케이스까지_넘긴다(unassigned_hub, assign_hub_usecase, caplog):
    store_id, hub = unassigned_hub

    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = SimpleNamespace(assign_hub_usecase=assign_hub_usecase)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: ADMIN
    client = TestClient(app, raise_server_exceptions=False)

    with caplog.at_level("INFO"):
        response = client.post(
            f"/api/v1/dashboard/stores/{store_id}/hubs",
            json={"mac_address": hub.mac_address, "name": "카운터 허브"},
        )

    assert response.status_code == 200, response.text[:200]
    records = audit_records(caplog, "hub_registered")
    assert len(records) == 1, "라우트를 지났는데 감사가 안 남았다"
    assert records[0]._obs["payload"]["member_id"] == ADMIN.member_id
