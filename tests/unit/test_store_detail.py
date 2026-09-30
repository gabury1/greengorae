import pytest

from app.common.error import AppException, StoreErrorCode
from app.core.application.store import GetStoreDetailUsecase
from app.core.application.store.store.get_store_detail_usecase import StoreDetailResult
from app.core.ports.contracts.dashboard import MetricView, StoreDetailView, StoreOwnerView


STORE_ID = "018ff6f2-7b4a-7000-8d84-54c93f5b8a68"


class FakeStoreDetailRepository:
    def __init__(self, detail: StoreDetailView | None):
        self.detail = detail
        self.calls = []

    def get_store_detail(self, store_id: str):
        self.calls.append(store_id)
        return self.detail


def store_detail(**overrides) -> StoreDetailView:
    data = {
        "id": STORE_ID,
        "name": "카페 서늘",
        "address": "서울 어딘가",
        "region": "서울",
        "store_type": "CAFE",
        "status": "ACTIVE",
        "latest_metric": MetricView(
            temperature_c=24.5,
            humidity_percent=51.0,
            measured_at="2026-06-11T10:00:00+00:00",
        ),
    }
    data.update(overrides)
    return StoreDetailView(**data)


def test_get_store_detail_moves_projection_into_result():
    """조회 투영을 그대로 흘리지 않고 `StoreDetailResult` 로 옮겨 담는다.

    전에는 이 자리가 `result is repository.detail` 이었다 — "그대로 흘린다"를 계약으로
    못박고 있었다. 라우터 쪽 테스트는 유즈케이스를 대역으로 갈아끼우므로 이 그물이
    없으면 옮겨 담기를 통째로 걷어도 아무도 안 잡는다(실측: 그렇게 해도 전부 그린이었다).
    """
    store_detail_repository = FakeStoreDetailRepository(store_detail())
    usecase = GetStoreDetailUsecase(store_detail_repository)

    result = usecase.execute(store_id=STORE_ID)

    assert store_detail_repository.calls == [STORE_ID]
    assert isinstance(result, StoreDetailResult)
    assert result is not store_detail_repository.detail
    assert result.id == STORE_ID
    assert result.latest_metric is not None
    assert result.latest_metric.temperature_c == 24.5


def test_get_store_detail_result_carries_every_owner():
    """소유자가 둘이면 `owners` 에 둘 다 실리고, `owner` 에는 첫 번째가 실린다.

    매장↔소유자는 멤버십을 거치는 N:M 이라 공동소유 매장이 있다. 라우터는 Result 를
    그대로 통과시키므로, 여기서 빠지면 응답에서도 빠진다 — 유즈케이스 반환 자체로 잰다.
    """
    owners = [
        StoreOwnerView(member_id="member-owner-1", name="김사장", email="owner@example.com"),
        StoreOwnerView(member_id="member-owner-2", name="박사장", phone="010-1111-2222"),
    ]
    store_detail_repository = FakeStoreDetailRepository(store_detail(owner=owners[0], owners=owners))
    usecase = GetStoreDetailUsecase(store_detail_repository)

    result = usecase.execute(store_id=STORE_ID)

    assert result.owner is not None
    assert result.owner.member_id == "member-owner-1"
    assert [owner.model_dump() for owner in result.owners] == [
        {"member_id": "member-owner-1", "name": "김사장", "email": "owner@example.com", "phone": None},
        {"member_id": "member-owner-2", "name": "박사장", "email": None, "phone": "010-1111-2222"},
    ]


def test_get_store_detail_result_has_no_owner_when_store_has_no_owner_membership():
    """소유자 멤버십이 아직 없는 매장은 `owners` 가 빈 리스트이고 `owner` 는 없다."""
    store_detail_repository = FakeStoreDetailRepository(store_detail())
    usecase = GetStoreDetailUsecase(store_detail_repository)

    result = usecase.execute(store_id=STORE_ID)

    assert result.owner is None
    assert result.owners == []


def test_get_store_detail_raises_when_store_does_not_exist():
    store_detail_repository = FakeStoreDetailRepository(None)
    usecase = GetStoreDetailUsecase(store_detail_repository)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(store_id=STORE_ID)

    assert exc_info.value.error_code == StoreErrorCode.STORE_NOT_FOUND
    assert store_detail_repository.calls == [STORE_ID]
