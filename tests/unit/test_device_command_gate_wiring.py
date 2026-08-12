"""명령 유즈케이스가 게이트를 **실제로 타는지** 재는 그물.

`NodeService.resolve_node_on_hub` 이 옳게 판정하는 것과, 유즈케이스가 그것을 부르는 것은
다른 사실이다. 게이트를 세워 놓고 배선을 빠뜨리면 아무것도 안 막힌다.

NOTE **거절할 때 명령이 안 나가는 것까지 잰다.** 예외만 재면 "거절했지만 이미 보낸 뒤" 를
   못 잡는다 — 그 경우 노드는 이미 바뀌었는데 요청자는 4xx 를 받아 재시도한다.
"""

from uuid import uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.auth.values.session import DashboardSession
from tests.conftest import make_hub, make_node

MAC = "AA:BB:CC:DD:EE:01"
ADMIN = DashboardSession(member_id="admin-1", email="a@example.com", is_platform_admin=True)


def _seed(fake_repo, *, hub, node=None):
    fake_repo.hubs[hub.id] = hub
    fake_repo._hub_mac_index[hub.mac_address] = hub.id
    if node is not None:
        fake_repo.nodes[node.id] = node


def _call(usecase, name, hub_id):
    """유즈케이스마다 다른 나머지 인자를 여기서 맞춘다."""
    if name == "set_interval":
        return usecase.execute(ADMIN, hub_id, MAC, 30)
    return usecase.execute(ADMIN, hub_id, MAC, "TCL112AC")


@pytest.fixture(params=["set_interval", "set_protocol"])
def command_case(request, set_interval_usecase, set_protocol_usecase):
    usecase = set_interval_usecase if request.param == "set_interval" else set_protocol_usecase
    return request.param, usecase


@pytest.mark.asyncio
async def test_그_허브의_노드면_명령이_나간다(command_case, fake_repo, fake_command_service):
    name, usecase = command_case
    hub = make_hub(store_id=uuid4())
    _seed(fake_repo, hub=hub, node=make_node(hub_id=hub.id, mac_address=MAC))

    await _call(usecase, name, str(hub.id))

    assert len(fake_command_service.sent_commands) == 1


@pytest.mark.asyncio
async def test_남의_허브에_붙은_노드면_명령이_안_나간다(command_case, fake_repo, fake_command_service):
    name, usecase = command_case
    target_hub = make_hub(store_id=uuid4())
    other_hub = make_hub(store_id=uuid4(), mac_address="FF:FF:FF:FF:FF:FF")
    _seed(fake_repo, hub=target_hub)
    _seed(fake_repo, hub=other_hub, node=make_node(hub_id=other_hub.id, mac_address=MAC))

    with pytest.raises(AppException) as caught:
        await _call(usecase, name, str(target_hub.id))

    assert caught.value.error_code is DeviceErrorCode.NODE_NOT_CONNECTED
    assert fake_command_service.sent_commands == [], "거절했는데 명령이 이미 나갔다"


@pytest.mark.asyncio
async def test_없는_노드면_명령이_안_나간다(command_case, fake_repo, fake_command_service):
    name, usecase = command_case
    hub = make_hub(store_id=uuid4())
    _seed(fake_repo, hub=hub)

    with pytest.raises(AppException) as caught:
        await _call(usecase, name, str(hub.id))

    assert caught.value.error_code is DeviceErrorCode.NODE_NOT_FOUND
    assert fake_command_service.sent_commands == [], "거절했는데 명령이 이미 나갔다"


@pytest.mark.asyncio
async def test_매장에서_뺀_허브면_명령이_안_나간다(command_case, fake_repo, fake_command_service):
    name, usecase = command_case
    hub = make_hub(store_id=None)
    _seed(fake_repo, hub=hub, node=make_node(hub_id=hub.id, mac_address=MAC))

    with pytest.raises(AppException) as caught:
        await _call(usecase, name, str(hub.id))

    assert caught.value.error_code is DeviceErrorCode.HUB_NOT_FOUND
    assert fake_command_service.sent_commands == [], "거절했는데 명령이 이미 나갔다"


@pytest.mark.asyncio
async def test_거절하면_감사도_안_남는다(command_case, fake_repo, caplog):
    """감사는 "보냈다" 의 기록이다. 안 보냈으면 남으면 안 된다."""
    name, usecase = command_case
    hub = make_hub(store_id=uuid4())
    _seed(fake_repo, hub=hub)

    with caplog.at_level("INFO"), pytest.raises(AppException):
        await _call(usecase, name, str(hub.id))

    audits = [r for r in caplog.records if getattr(r, "_obs", {}).get("log_group") == "audit"]
    assert audits == [], f"안 보냈는데 감사가 남았다: {[r._obs['event'] for r in audits]}"
