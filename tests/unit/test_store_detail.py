import pytest

from app.common.error import AppException, DashboardErrorCode
from app.core.application.store import GetStoreDetailUsecase
from app.core.domain.models import DashboardMetric, DashboardStoreDetail


STORE_ID = "018ff6f2-7b4a-7000-8d84-54c93f5b8a68"


class FakeStoreDetailRepository:
    def __init__(self, detail: DashboardStoreDetail | None):
        self.detail = detail
        self.calls = []

    def get_store_detail(self, store_id: str):
        self.calls.append(store_id)
        return self.detail


def store_detail(**overrides) -> DashboardStoreDetail:
    data = {
        "id": STORE_ID,
        "name": "카페 서늘",
        "address": "서울 어딘가",
        "region": "서울",
        "store_type": "CAFE",
        "status": "ACTIVE",
        "latest_metric": DashboardMetric(
            temperature_c=24.5,
            humidity_percent=51.0,
            measured_at="2026-06-11T10:00:00+00:00",
        ),
    }
    data.update(overrides)
    return DashboardStoreDetail(**data)


def test_get_store_detail_returns_repository_detail_unchanged():
    store_detail_repository = FakeStoreDetailRepository(store_detail())
    usecase = GetStoreDetailUsecase(store_detail_repository)

    result = usecase.execute(STORE_ID)

    assert store_detail_repository.calls == [STORE_ID]
    assert result is store_detail_repository.detail


def test_get_store_detail_raises_when_store_does_not_exist():
    store_detail_repository = FakeStoreDetailRepository(None)
    usecase = GetStoreDetailUsecase(store_detail_repository)

    with pytest.raises(AppException) as exc_info:
        usecase.execute(STORE_ID)

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND
    assert store_detail_repository.calls == [STORE_ID]
