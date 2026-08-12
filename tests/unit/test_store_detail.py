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


def test_get_store_detail_result_carries_single_owner_only():
    """소유자가 둘이어도 응답 본문에는 `owner` 하나만 실린다.

    투영은 `owners`(복수)를 들고 있지만 `StoreDetailResult` 는 그 필드를 걷었다
    (`_to_result` 의 TODO(공동소유) 참조). 라우터가 아니라 여기서 좁혀지는 것이
    이 판의 규율이라, 유즈케이스 반환 자체로 잰다.
    """
    owners = [
        StoreOwnerView(member_id="member-owner-1", name="김사장", email="owner@example.com"),
        StoreOwnerView(member_id="member-owner-2", name="박사장"),
    ]
    store_detail_repository = FakeStoreDetailRepository(store_detail(owner=owners[0], owners=owners))
    usecase = GetStoreDetailUsecase(store_detail_repository)

    result = usecase.execute(store_id=STORE_ID)

    assert result.owner is not None
    assert result.owner.member_id == "member-owner-1"
    assert not hasattr(result, "owners")


def test_get_store_detail_raises_when_store_does_not_exist():
    store_detail_repository = FakeStoreDetailRepository(None)
    usecase = GetStoreDetailUsecase(store_detail_repository)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(store_id=STORE_ID)

    assert exc_info.value.error_code == StoreErrorCode.STORE_NOT_FOUND
    assert store_detail_repository.calls == [STORE_ID]
