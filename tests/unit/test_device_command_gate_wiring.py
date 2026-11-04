"""설정 유즈케이스가 게이트를 **실제로 타는지** 재는 그물.

`NodeService.resolve_node_on_hub` 이 옳게 판정하는 것과, 유즈케이스가 그것을 부르는 것은
다른 사실이다. 게이트를 세워 놓고 배선을 빠뜨리면 아무것도 안 막힌다.

NOTE **거절할 때 명령이 기록되지도 큐에 들어가지도 않는 것까지 잰다.** 예외만 재면 "거절했지만
   이미 넘긴 뒤" 를 못 잡는다 — 그 경우 노드는 바뀌는데 요청자는 4xx 를 받아 재시도한다.

노드를 겨냥한 설정 넷이 모두 같은 게이트(`NodeService.resolve_node_on_hub`)를 지난다.
"""

from uuid import uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.values.device_setting import NodeTest, ResetNode, SetInterval, SetProtocol
from tests.conftest import make_hub, make_node

MAC = "AA:BB:CC:DD:EE:01"
ADMIN = DashboardSession(
    member_id="019701ce-0000-7000-8000-00000000a001", email="a@example.com", is_platform_admin=True
)


def _seed(fake_repo, *, hub, node=None):
    fake_repo.hubs[hub.id] = hub
    fake_repo._hub_mac_index[hub.mac_address] = hub.id
    if node is not None:
        fake_repo.nodes[node.id] = node


@pytest.fixture(
    params=[
        SetInterval(node_mac=MAC, interval_sec=30),
        SetProtocol(node_mac=MAC, protocol="TCL112AC"),
        NodeTest(node_mac=MAC),
        ResetNode(node_mac=MAC),
    ],
    ids=lambda setting: type(setting).__name__,
)
def setting(request):
    return request.param


@pytest.mark.asyncio
async def test_그_허브의_노드면_명령이_나간다(
    send_device_setting_usecase, setting, fake_repo, fake_device_command_repo, fake_job_queue
):
    hub = make_hub(store_id=uuid4())
    _seed(fake_repo, hub=hub, node=make_node(hub_id=hub.id, mac_address=MAC))

    await send_device_setting_usecase.execute(ADMIN, str(hub.id), setting)

    assert len(fake_device_command_repo.created) == 1
    assert len(fake_job_queue.jobs) == 1


@pytest.mark.asyncio
async def test_남의_허브에_붙은_노드면_명령이_안_나간다(
    send_device_setting_usecase, setting, fake_repo, fake_device_command_repo, fake_job_queue
):
    target_hub = make_hub(store_id=uuid4())
    other_hub = make_hub(store_id=uuid4(), mac_address="FF:FF:FF:FF:FF:FF")
    _seed(fake_repo, hub=target_hub)
    _seed(fake_repo, hub=other_hub, node=make_node(hub_id=other_hub.id, mac_address=MAC))

    with pytest.raises(AppException) as caught:
        await send_device_setting_usecase.execute(ADMIN, str(target_hub.id), setting)

    assert caught.value.error_code is DeviceErrorCode.NODE_NOT_CONNECTED
    assert fake_device_command_repo.created == [], "거절했는데 명령이 이미 기록됐다"
    assert fake_job_queue.jobs == [], "거절했는데 명령이 이미 큐에 들어갔다"


@pytest.mark.asyncio
async def test_없는_노드면_명령이_안_나간다(
    send_device_setting_usecase, setting, fake_repo, fake_device_command_repo, fake_job_queue
):
    hub = make_hub(store_id=uuid4())
    _seed(fake_repo, hub=hub)

    with pytest.raises(AppException) as caught:
        await send_device_setting_usecase.execute(ADMIN, str(hub.id), setting)

    assert caught.value.error_code is DeviceErrorCode.NODE_NOT_FOUND
    assert fake_device_command_repo.created == [], "거절했는데 명령이 이미 기록됐다"
    assert fake_job_queue.jobs == [], "거절했는데 명령이 이미 큐에 들어갔다"


@pytest.mark.asyncio
async def test_매장에서_뺀_허브면_명령이_안_나간다(
    send_device_setting_usecase, setting, fake_repo, fake_device_command_repo, fake_job_queue
):
    hub = make_hub(store_id=None)
    _seed(fake_repo, hub=hub, node=make_node(hub_id=hub.id, mac_address=MAC))

    with pytest.raises(AppException) as caught:
        await send_device_setting_usecase.execute(ADMIN, str(hub.id), setting)

    assert caught.value.error_code is DeviceErrorCode.HUB_NOT_FOUND
    assert fake_device_command_repo.created == [], "거절했는데 명령이 이미 기록됐다"
    assert fake_job_queue.jobs == [], "거절했는데 명령이 이미 큐에 들어갔다"


@pytest.mark.asyncio
async def test_거절하면_감사도_안_남는다(send_device_setting_usecase, setting, fake_repo, caplog):
    """감사는 "접수했다" 의 기록이다. 거절했으면 남으면 안 된다."""
    hub = make_hub(store_id=uuid4())
    _seed(fake_repo, hub=hub)

    with caplog.at_level("INFO"), pytest.raises(AppException):
        await send_device_setting_usecase.execute(ADMIN, str(hub.id), setting)

    audits = [r for r in caplog.records if getattr(r, "_obs", {}).get("log_group") == "audit"]
    assert audits == [], f"안 보냈는데 감사가 남았다: {[r._obs['event'] for r in audits]}"
