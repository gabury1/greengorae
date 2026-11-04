"""`HubService.resolve` — 허브 식별자(UUID · MAC)를 허브 엔티티로 세운다. 매장 할당은 보지 않는다."""

from uuid import uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from tests.conftest import make_hub

MAC = "9E:1F:00:00:0C:01"


def test_resolve_by_uuid_and_by_mac_give_the_same_hub(fake_repo, hub_service) -> None:
    hub = make_hub(mac_address=MAC)
    fake_repo.hubs[hub.id] = hub
    fake_repo._hub_mac_index[MAC] = hub.id

    assert hub_service.resolve(str(hub.id)).id == hub.id
    assert hub_service.resolve(MAC).id == hub.id


def test_an_unassigned_hub_still_resolves(fake_repo, hub_service) -> None:
    # 설정 명령은 매장에서 뗀 허브에도 보낼 수 있어야 한다(허브 재시작 · 상태 요청).
    hub = make_hub(mac_address=MAC, store_id=None)
    fake_repo.hubs[hub.id] = hub
    fake_repo._hub_mac_index[MAC] = hub.id

    assert hub_service.resolve(MAC).store_id is None


@pytest.mark.parametrize("unknown", [str(uuid4()), "9E:1F:00:00:0C:FF"])
def test_an_unknown_hub_is_hub_not_found(hub_service, unknown) -> None:
    with pytest.raises(AppException) as exc:
        hub_service.resolve(unknown)
    assert exc.value.error_code is DeviceErrorCode.HUB_NOT_FOUND
