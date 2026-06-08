import pytest

from app.common.error import AppException, DashboardErrorCode
from app.core.application.dashboard import GetSavingsEstimateUsecase
from app.core.domain.models import DashboardSavingsCandidate, DashboardSavingsEstimateInputs


class FakeDashboardSavingsRepository:
    def __init__(self, inputs):
        self.inputs = inputs
        self.calls = []

    def get_dashboard_savings_estimate_inputs(self, store_id: str, period: str):
        self.calls.append((store_id, period))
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
    usecase = GetSavingsEstimateUsecase(repo)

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
    usecase = GetSavingsEstimateUsecase(FakeDashboardSavingsRepository(inputs))

    result = usecase.execute("store-1", "today")

    assert result.estimated_kwh is None
    assert result.avoided_runtime_min is None
    assert result.assumed_power_kw is None
    assert result.ac_count == 2
    assert result.confidence == "insufficient_data"
    assert result.is_metered is False


def test_savings_estimate_rejects_unsupported_period():
    usecase = GetSavingsEstimateUsecase(FakeDashboardSavingsRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute("store-1", "week")

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_INVALID_PERIOD


def test_savings_estimate_raises_when_store_does_not_exist():
    usecase = GetSavingsEstimateUsecase(FakeDashboardSavingsRepository(None))

    with pytest.raises(AppException) as exc_info:
        usecase.execute("missing-store", "today")

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND
