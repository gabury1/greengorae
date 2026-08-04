"""명령을 보내기 전에 "그 노드가 그 허브 것인가" 를 묻는 게이트.

왜 필요한가: 지금 `set-interval`·`set-protocol` 은 경로의 MAC 을 **아무 검증 없이**
      `Command.target` 으로 실어 보낸다. MAC 한 글자가 틀려도, 남의 허브 노드여도,
      매장에서 뺀 허브여도 명령은 나가고 요청자는 200 과 `cmd_id` 를 받는다.
      잘못 갔다는 것을 알 방법이 없다.

무엇을 재나 — 거절할 때 **명령이 안 나가는 것**까지 잰다. 예외만 재면 "거절했지만 이미
      보낸 뒤" 를 못 잡는다.

NOTE 매장 축: `Hub.store_id` 는 Optional 이고 `hub_service.unregister` 는 허브를 매장에서
   뺄 때 노드의 `hub_id` 를 그대로 둔다 — **매장 없는 허브의 노드**가 실제로 생긴다.
   그 상태에 명령이 나가면 안 된다.
"""

from uuid import uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from tests.conftest import make_hub, make_node

MAC = "AA:BB:CC:DD:EE:01"


def _register(fake_repo, *, hub, node=None):
    """fake 저장소에 허브(와 노드)를 심는다.

    NOTE **MAC 인덱스까지 채운다.** 대역의 `find_by` 는 `_hub_mac_index` 를 보는데, 그건
    실 어댑터의 `uq_hubs_mac_address` 자리다. dict 에만 넣으면 "행은 있는데 유니크 인덱스는
    없는" 상태가 되어, MAC 으로 찾는 경로만 조용히 못 찾는다.
    """
    fake_repo.hubs[hub.id] = hub
    fake_repo._hub_mac_index[hub.mac_address] = hub.id
    if node is not None:
        fake_repo.nodes[node.id] = node
    return hub, node


class TestResolveNodeOnHub:
    def test_그_허브의_노드면_돌려준다(self, node_service, fake_repo):
        hub = make_hub(store_id=uuid4())
        node = make_node(hub_id=hub.id, mac_address=MAC)
        _register(fake_repo, hub=hub, node=node)

        found = node_service.resolve_node_on_hub(mac_address=MAC, hub_id=str(hub.id))

        assert found.id == node.id

    def test_허브를_MAC_으로_불러도_같다(self, node_service, fake_repo):
        # 경로의 hub_id 는 UUID 일 수도 MAC 일 수도 있다(`send_command` 계약과 같은 자유).
        hub = make_hub(store_id=uuid4())
        node = make_node(hub_id=hub.id, mac_address=MAC)
        _register(fake_repo, hub=hub, node=node)

        found = node_service.resolve_node_on_hub(mac_address=MAC, hub_id=hub.mac_address)

        assert found.id == node.id

    def test_없는_허브면_거절한다(self, node_service):
        with pytest.raises(AppException) as caught:
            node_service.resolve_node_on_hub(mac_address=MAC, hub_id=str(uuid4()))

        assert caught.value.error_code is DeviceErrorCode.HUB_NOT_FOUND

    def test_매장에서_뺀_허브면_거절한다(self, node_service, fake_repo):
        # `unregister` 는 노드의 hub_id 를 안 건드린다 — 이 상태가 실제로 생긴다.
        hub = make_hub(store_id=None)
        node = make_node(hub_id=hub.id, mac_address=MAC)
        _register(fake_repo, hub=hub, node=node)

        with pytest.raises(AppException) as caught:
            node_service.resolve_node_on_hub(mac_address=MAC, hub_id=str(hub.id))

        assert caught.value.error_code is DeviceErrorCode.HUB_NOT_FOUND

    def test_없는_노드면_거절한다(self, node_service, fake_repo):
        hub = make_hub(store_id=uuid4())
        _register(fake_repo, hub=hub)

        with pytest.raises(AppException) as caught:
            node_service.resolve_node_on_hub(mac_address="00:00:00:00:00:00", hub_id=str(hub.id))

        assert caught.value.error_code is DeviceErrorCode.NODE_NOT_FOUND

    def test_남의_허브에_붙은_노드면_거절한다(self, node_service, fake_repo):
        # 이 판의 핵심 — MAC 오타 하나가 엉뚱한 노드를 건드리는 것을 여기서 막는다.
        target_hub = make_hub(store_id=uuid4())
        other_hub = make_hub(store_id=uuid4(), mac_address="FF:FF:FF:FF:FF:FF")
        node = make_node(hub_id=other_hub.id, mac_address=MAC)
        fake_repo.hubs[target_hub.id] = target_hub
        _register(fake_repo, hub=other_hub, node=node)

        with pytest.raises(AppException) as caught:
            node_service.resolve_node_on_hub(mac_address=MAC, hub_id=str(target_hub.id))

        assert caught.value.error_code is DeviceErrorCode.NODE_NOT_CONNECTED
