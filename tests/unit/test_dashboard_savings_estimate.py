import pytest

from app.common.error import AppException, DashboardErrorCode
from app.core.application.insights import GetSavingsEstimateUsecase
from app.core.domain.models import DashboardSavingsCandidate, DashboardSavingsEstimateInputs
from app.core.domain.services import SavingsEstimateService


class FakeDashboardSavingsRepository:
    def __init__(self, inputs):
        self.inputs = inputs
        self.calls = []

    def get_dashboard_savings_estimate_inputs(self, store_id: str, period: str):
        self.calls.append((store_id, period))
        # 진짜 저장소 계약을 반영한다 — 매장이 없으면 반환값이 아니라 도메인 에러로 알린다.
        # inputs=None 은 이 스텁에서 "그 매장 없음"을 뜻한다.
        if self.inputs is None:
            raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)
        return self.inputs


def test_savings_estimate_calculates_acknowledged_cooling_runtime_savings():
    inputs = DashboardSavingsEstimateInputs(
        active_ac_count=3,
        candidates=[
            DashboardSavingsCandidate(
                aircon_id="aircon-1",
                decided_action="COOL_OFF",
                avoided_runtime_min=30,
                rated_kw=2.4,
            ),
            DashboardSavingsCandidate(
                aircon_id="aircon-2",
                decided_action="FAN_ONLY",
                avoided_runtime_min=15,
                rated_kw=1.2,
            ),
            DashboardSavingsCandidate(
                aircon_id="aircon-3",
                decided_action="ADJUST_TEMP",
                avoided_runtime_min=30,
                rated_kw=3.0,
            ),
            DashboardSavingsCandidate(
                aircon_id="aircon-4",
                decided_action="HEAT_ON",
                avoided_runtime_min=30,
                rated_kw=3.0,
            ),
        ],
    )
    repo = FakeDashboardSavingsRepository(inputs)
    usecase = GetSavingsEstimateUsecase(repo, SavingsEstimateService())

    result = usecase.execute("store-1", "today")

    assert repo.calls == [("store-1", "today")]
    assert result.period == "today"
    assert result.estimated_kwh == pytest.approx(1.5)
    assert result.avoided_runtime_min == 45
    assert result.assumed_power_kw == pytest.approx(3.6)
    assert result.ac_count == 3
    assert result.confidence == "low"
    assert result.is_metered is False


def test_savings_estimate_returns_insufficient_data_when_reasoning_is_missing():
    inputs = DashboardSavingsEstimateInputs(
        active_ac_count=2,
        candidates=[
            DashboardSavingsCandidate(
                aircon_id="aircon-1",
                decided_action="COOL_OFF",
                avoided_runtime_min=None,
                rated_kw=2.4,
            )
        ],
    )
    usecase = GetSavingsEstimateUsecase(FakeDashboardSavingsRepository(inputs), SavingsEstimateService())

    result = usecase.execute("store-1", "today")

    assert result.estimated_kwh is None
    assert result.avoided_runtime_min is None
    assert result.assumed_power_kw is None
    assert result.ac_count == 2
    assert result.confidence == "insufficient_data"
    assert result.is_metered is False


def test_savings_estimate_rejects_unsupported_period():
    usecase = GetSavingsEstimateUsecase(FakeDashboardSavingsRepository(None), SavingsEstimateService())

    with pytest.raises(AppException) as exc_info:
        usecase.execute("store-1", "week")

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_INVALID_PERIOD


def test_savings_estimate_propagates_store_not_found_from_repository():
    """매장 없음은 저장소가 도메인 에러로 확정하고, 유스케이스는 삼키지 않고 통과시킨다."""
    usecase = GetSavingsEstimateUsecase(FakeDashboardSavingsRepository(None), SavingsEstimateService())

    with pytest.raises(AppException) as exc_info:
        usecase.execute("missing-store", "today")

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND
