"""허브가 **엔티티째로 응답에 실리지 않는지** 재는 그물.

격자 §2 가 못박은 자리다 — *"어딘가에서 이 부품을 그대로 응답에 실으면 필드 이름이 외부
계약이 되고, 엔티티 흡수가 그대로 API 파괴가 된다."* 에어컨은 `AirconDetailResult` 로
닫았는데 허브는 열려 있었다.
"""

from datetime import datetime, timezone
from uuid import uuid4

from app.core.application.device.result.hub_detail_result import HubDetailResult
from app.core.domain.models.device.hub import Hub

NOW = datetime(2026, 8, 5, 12, 0, tzinfo=timezone.utc)

CONTRACT_FIELDS = {
    "id",
    "store_id",
    "name",
    "mac_address",
    "firmware_version",
    "ip_address",
    "status",
    "node_count",
    "last_seen_at",
    "created_at",
    "updated_at",
}


class _HubWithInternal(Hub):
    internal_note: str = "새면 안 되는 값"


def _hub(**overrides) -> Hub:
    hub = Hub(
        id=uuid4(),
        store_id=uuid4(),
        name="카운터 허브",
        mac_address="AA:BB:CC:DD:EE:00",
        firmware_version="1.0.0",
        created_at=NOW,
        updated_at=NOW,
    )
    return hub.model_copy(update=overrides) if overrides else hub


def test_계약_필드가_정확히_이것들이다():
    assert set(HubDetailResult.model_fields) == CONTRACT_FIELDS


def test_도메인에_필드가_늘어도_응답에_안_샌다():
    # 이 그물이 없으면 `Hub` 에 내부 필드를 더한 날 그것이 API 로 나간다.
    leaky = _HubWithInternal(**_hub().model_dump())

    assert "internal_note" not in HubDetailResult.of(leaky).model_dump()


def test_공장_등록만_된_허브는_매장이_없다():
    assert HubDetailResult.of(_hub(store_id=None)).store_id is None


def test_바꿀_수_없다():
    import pytest
    from pydantic import ValidationError

    result = HubDetailResult.of(_hub())
    with pytest.raises(ValidationError):
        result.name = "다른 이름"


class TestUsecasesReturnResultNotEntity:
    """유즈케이스가 **엔티티가 아닌 Result** 를 돌려주는지.

    NOTE wire 스냅샷으로는 이걸 못 잰다. `Hub` 와 `HubDetailResult` 는 필드가 같아
    직렬화 바이트가 똑같다 — 엔티티를 그대로 돌려주게 망가뜨려도 79건이 초록이었다
    (2026-08-05 뮤테이션). 타입 자체를 물어야 한다.
    """

    def test_등록이_Result_를_돌려준다(self, register_hub_usecase, fake_repo, fake_store_queries):
        from uuid import uuid4
        from app.core.domain.models.auth.values.session import DashboardSession
        from tests.conftest import make_hub

        admin = DashboardSession(member_id="a-1", email="a@b.c", is_platform_admin=True)
        store_id = uuid4()
        fake_store_queries.stores.add(store_id)
        hub = make_hub(store_id=None, mac_address="AA:BB:CC:DD:EE:00")
        fake_repo.hubs[hub.id] = hub
        fake_repo._hub_mac_index[hub.mac_address] = hub.id

        result = register_hub_usecase.execute(admin, hub.mac_address, store_id, "카운터")

        assert isinstance(result, HubDetailResult)
        assert not isinstance(result, Hub), "엔티티가 그대로 나간다"

    def test_목록이_Result_를_돌려준다(self, list_hubs_usecase, fake_repo):
        from uuid import uuid4
        from tests.conftest import make_hub

        store_id = uuid4()
        hub = make_hub(store_id=store_id)
        fake_repo.hubs[hub.id] = hub

        items = list_hubs_usecase.execute(store_id)

        assert items and all(isinstance(item, HubDetailResult) for item in items)
        assert not any(isinstance(item, Hub) for item in items), "엔티티가 그대로 나간다"
