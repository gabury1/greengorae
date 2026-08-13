"""허브·노드로 나가는 명령이 **누가 시켰는지**를 남기는지 재는 그물.

무엇을 재나: 여섯 유즈케이스가 감사 로그를 발행하고, 그 payload 에 행위자(`member_id`)와
      대상(허브·노드)이 함께 실리는 것.
왜 재나: 전에는 이 경로가 전역 `X-API-Key` 하나로 열렸고 그 키에는 누가 눌렀는지가 없었다.
      자격을 관리자 세션으로 옮긴 것(`255a7ba`)은 **감사를 붙일 자리를 만든 것**이고,
      실제로 남기는 것은 이 커밋이다. 자리만 만들고 안 쓰면 아무것도 안 바뀐다.

NOTE 명령 발행은 **비동기**다 — 로그가 뜻하는 것은 "허브에 보냈다"이지 "노드가 리셋됐다"가
   아니다. 결과는 ACK 로 따로 온다(`process_ack`). 이벤트 이름을 `…_commanded` 로 둔 이유다.
"""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_dashboard_admin_session
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.domain.models.auth.values.session import DashboardSession
from tests.conftest import make_hub, make_node

HUB = "AA:BB:CC:DD:EE:00"  # 심어 둘 허브의 MAC — `set-*` 둘은 실재하는 허브를 요구한다
NODE = "AA:BB:CC:DD:EE:01"
ADMIN = DashboardSession(member_id="admin-42", email="admin@example.com", is_platform_admin=True)

# (fixture 이름, 기대 이벤트, execute 에 넘길 나머지 인자)
CASES = [
    pytest.param("reset_node_usecase", "node_reset_commanded", (HUB, NODE), id="reset_node"),
    pytest.param("reset_hub_usecase", "hub_reset_commanded", (HUB,), id="reset_hub"),
    pytest.param("hub_status_usecase", "hub_status_commanded", (HUB,), id="hub_status"),
    pytest.param("set_interval_usecase", "node_interval_commanded", (HUB, NODE, 30), id="set_interval"),
    pytest.param(
        "set_protocol_usecase", "node_protocol_commanded", (HUB, NODE, "TCL112AC"), id="set_protocol"
    ),
    pytest.param("test_usecase", "node_test_commanded", (HUB, NODE), id="test"),
]


@pytest.fixture(autouse=True)
def _seed_hub_and_node(fake_repo):
    """허브 하나와 그 허브의 노드 하나를 심는다.

    `set-interval`·`set-protocol` 은 2026-08-04 부터 보내기 전에 대상을 확인한다
    (`NodeService.resolve_node_on_hub`). 나머지 넷은 아직 안 묻지만, 같은 무대를 쓰는 것이
    "명령마다 감사 한 줄" 이라는 이 파일의 관심사를 흐리지 않는다.
    """
    from uuid import uuid4

    hub = make_hub(store_id=uuid4(), mac_address=HUB)
    fake_repo.hubs[hub.id] = hub
    fake_repo._hub_mac_index[hub.mac_address] = hub.id
    node = make_node(hub_id=hub.id, mac_address=NODE)
    fake_repo.nodes[node.id] = node
    return hub, node


def audit_records(caplog, event: str) -> list:
    return [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == event]


@pytest.mark.asyncio
@pytest.mark.parametrize("fixture_name,event,args", CASES)
async def test_command_leaves_an_audit_trail_naming_the_actor(request, caplog, fixture_name, event, args):
    """명령 한 건마다 감사 한 줄. 그 줄이 행위자를 이름으로 댄다."""
    usecase = request.getfixturevalue(fixture_name)

    with caplog.at_level("INFO"):
        await usecase.execute(ADMIN, *args)

    records = audit_records(caplog, event)
    assert len(records) == 1, f"{event} 감사 로그가 {len(records)}건이다 (1건이어야 한다)"

    obs = records[0]._obs
    assert obs["log_group"] == "audit", f"log_group={obs.get('log_group')!r}"
    payload = obs["payload"]
    assert payload["member_id"] == ADMIN.member_id, f"{event} 가 행위자를 안 남긴다 (payload={payload})"
    assert payload["hub_id"] == HUB, f"{event} 가 대상 허브를 안 남긴다 (payload={payload})"


@pytest.mark.asyncio
@pytest.mark.parametrize("fixture_name,event,args", CASES)
async def test_audit_carries_the_command_id_for_tracking(request, caplog, fixture_name, event, args):
    """감사 줄에 `cmd_id` 가 있어야 ACK 와 이어붙일 수 있다.

    없으면 "누가 시켰나" 와 "그래서 됐나" 가 따로 놀아 사후 추적이 끊긴다.
    """
    usecase = request.getfixturevalue(fixture_name)

    with caplog.at_level("INFO"):
        await usecase.execute(ADMIN, *args)

    payload = audit_records(caplog, event)[0]._obs["payload"]
    assert isinstance(payload.get("cmd_id"), int), f"{event} payload={payload}"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fixture_name,event,args",
    [c for c in CASES if c.values[2][1:] and c.values[2][1] == NODE],
)
async def test_node_targeted_commands_name_the_node(request, caplog, fixture_name, event, args):
    """노드를 겨냥한 명령은 어느 노드였는지도 남긴다 (허브만으로는 못 좁힌다)."""
    usecase = request.getfixturevalue(fixture_name)

    with caplog.at_level("INFO"):
        await usecase.execute(ADMIN, *args)

    payload = audit_records(caplog, event)[0]._obs["payload"]
    assert payload.get("node_mac") == NODE, f"{event} payload={payload}"


def test_router_hands_the_whole_session_to_the_usecase(caplog, reset_node_usecase):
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
    app.state.container = SimpleNamespace(reset_node_usecase=reset_node_usecase)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: ADMIN
    client = TestClient(app, raise_server_exceptions=False)

    with caplog.at_level("INFO"):
        response = client.post(f"/api/v1/devices/hubs/{HUB}/nodes/{NODE}/reset")

    assert response.status_code == 200, f"body={response.text[:200]}"
    records = audit_records(caplog, "node_reset_commanded")
    assert len(records) == 1, "라우트를 지났는데 감사가 안 남았다"
    assert records[0]._obs["payload"]["member_id"] == ADMIN.member_id
