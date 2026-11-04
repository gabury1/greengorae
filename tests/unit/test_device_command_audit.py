"""허브·노드로 나가는 명령이 **누가 시켰는지**를 남기는지 재는 그물.

무엇을 재나: 설정 여섯이 감사 로그를 발행하고, 그 payload 에 행위자(`member_id`)와
      대상(허브·노드)이 함께 실리는 것. 여섯은 모두 `SendDeviceSettingUsecase` 하나로 간다.
왜 재나: 전에는 이 경로가 전역 `X-API-Key` 하나로 열렸고 그 키에는 누가 눌렀는지가 없었다.
      자격을 관리자 세션으로 옮긴 것(`255a7ba`)은 **감사를 붙일 자리를 만든 것**이고,
      실제로 남기는 것은 이 커밋이다. 자리만 만들고 안 쓰면 아무것도 안 바뀐다.

NOTE 로그가 뜻하는 것은 "명령을 접수했다"이지 "노드가 리셋됐다"가 아니다. 발행은 제어 워커가
   하고 결과는 ACK 로 따로 온다(`process_ack`). 이벤트 이름을 `…_commanded` 로 둔 이유다.
"""

from types import SimpleNamespace

from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_dashboard_admin_session
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.values.device_setting import (
    HubStatus,
    NodeTest,
    ResetHub,
    ResetNode,
    SetInterval,
    SetProtocol,
)
from tests.conftest import make_hub, make_node

HUB = "AA:BB:CC:DD:EE:00"  # 심어 둘 허브의 MAC — 감사에는 MAC 이 남는다
HUB_ID = UUID("019701ce-0000-7000-8000-0000000000e0")  # 그 허브의 UUID — 경로와 유즈케이스는 이것을 받는다
NODE = "AA:BB:CC:DD:EE:01"
# 기록하는 행의 지시자 칸이 UUID 라 행위자도 UUID 다.
ADMIN = DashboardSession(
    member_id="019701ce-0000-7000-8000-00000000a042", email="admin@example.com", is_platform_admin=True
)

# (설정, 기대 이벤트)
CASES = [
    pytest.param(ResetNode(node_mac=NODE), "node_reset_commanded", id="reset_node"),
    pytest.param(ResetHub(), "hub_reset_commanded", id="reset_hub"),
    pytest.param(HubStatus(), "hub_status_commanded", id="hub_status"),
    pytest.param(SetInterval(node_mac=NODE, interval_sec=30), "node_interval_commanded", id="set_interval"),
    pytest.param(
        SetProtocol(node_mac=NODE, protocol="TCL112AC"), "node_protocol_commanded", id="set_protocol"
    ),
    pytest.param(NodeTest(node_mac=NODE), "node_test_commanded", id="test"),
]


@pytest.fixture(autouse=True)
def _seed_hub_and_node(fake_repo):
    """허브 하나와 그 허브의 노드 하나를 심는다.

    설정 명령은 보내기 전에 허브를 세우고, 노드 설정이면 그 허브의 노드인지 확인한다
    (`HubService.get_by_id` · `NodeService.resolve_node_on_hub`).
    """
    from uuid import uuid4

    hub = make_hub(store_id=uuid4(), mac_address=HUB, id=HUB_ID)
    fake_repo.hubs[hub.id] = hub
    fake_repo._hub_mac_index[hub.mac_address] = hub.id
    node = make_node(hub_id=hub.id, mac_address=NODE)
    fake_repo.nodes[node.id] = node
    return hub, node


def audit_records(caplog, event: str) -> list:
    return [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == event]


@pytest.mark.asyncio
@pytest.mark.parametrize("setting,event", CASES)
async def test_command_leaves_an_audit_trail_naming_the_actor(
    send_device_setting_usecase, caplog, setting, event
):
    """명령 한 건마다 감사 한 줄. 그 줄이 행위자를 이름으로 댄다."""
    with caplog.at_level("INFO"):
        await send_device_setting_usecase.execute(ADMIN, HUB_ID, setting)

    records = audit_records(caplog, event)
    assert len(records) == 1, f"{event} 감사 로그가 {len(records)}건이다 (1건이어야 한다)"

    obs = records[0]._obs
    assert obs["log_group"] == "audit", f"log_group={obs.get('log_group')!r}"
    payload = obs["payload"]
    assert payload["member_id"] == ADMIN.member_id, f"{event} 가 행위자를 안 남긴다 (payload={payload})"
    assert payload["hub_id"] == HUB, f"{event} 가 대상 허브를 안 남긴다 (payload={payload})"


@pytest.mark.asyncio
@pytest.mark.parametrize("setting,event", CASES)
async def test_audit_carries_the_command_id_for_tracking(send_device_setting_usecase, caplog, setting, event):
    """감사 줄에 `cmd_id` 가 있어야 ACK 와 이어붙일 수 있다.

    없으면 "누가 시켰나" 와 "그래서 됐나" 가 따로 놀아 사후 추적이 끊긴다.
    """
    with caplog.at_level("INFO"):
        await send_device_setting_usecase.execute(ADMIN, HUB_ID, setting)

    payload = audit_records(caplog, event)[0]._obs["payload"]
    assert isinstance(payload.get("cmd_id"), int), f"{event} payload={payload}"


@pytest.mark.asyncio
@pytest.mark.parametrize("setting,event", [c for c in CASES if c.values[0].node_mac == NODE])
async def test_node_targeted_commands_name_the_node(send_device_setting_usecase, caplog, setting, event):
    """노드를 겨냥한 명령은 어느 노드였는지도 남긴다 (허브만으로는 못 좁힌다)."""
    with caplog.at_level("INFO"):
        await send_device_setting_usecase.execute(ADMIN, HUB_ID, setting)

    payload = audit_records(caplog, event)[0]._obs["payload"]
    assert payload.get("node_mac") == NODE, f"{event} payload={payload}"


def test_router_hands_the_whole_session_to_the_usecase(caplog, send_device_setting_usecase):
    """라우터가 세션을 **온전히** 넘기는지 — 라우트부터 감사까지 한 줄로 관통해서 잰다.

    NOTE 이 그물이 왜 따로 필요한가: `tests/wire/` 는 유즈케이스를 stub 으로 갈아끼우고
    그 stub 은 아무 인자나 받는다. 그래서 라우터가 `admin` 대신 `admin.member_id`(문자열)를
    넘기도록 망가뜨려도 **전건이 초록으로 남았다**(2026-08-04 뮤테이션으로 확인). 실제로는
    유즈케이스가 `.member_id` 를 찾다 터지는 런타임 500 이다.

    진짜 유즈케이스를 컨테이너에 꽂아 그 구멍을 막는다.
    """
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = SimpleNamespace(send_device_setting_usecase=send_device_setting_usecase)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: ADMIN
    client = TestClient(app, raise_server_exceptions=False)

    with caplog.at_level("INFO"):
        response = client.post(f"/api/v1/devices/hubs/{HUB_ID}/nodes/{NODE}/reset")

    assert response.status_code == 200, f"body={response.text[:200]}"
    records = audit_records(caplog, "node_reset_commanded")
    assert len(records) == 1, "라우트를 지났는데 감사가 안 남았다"
    assert records[0]._obs["payload"]["member_id"] == ADMIN.member_id
