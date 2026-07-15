from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models import DashboardSavingsEstimate
from app.core.domain.services import SavingsEstimateService


class GetSavingsEstimateUsecase:
    METHOD = "control_decision_reasoning_based"
    BASIS = "ACK 된 자동제어 판단의 avoided_runtime_min과 에어컨 rated_kw 기준 추정"
    INSUFFICIENT_BASIS = "ACK 된 자동제어 판단 또는 avoided_runtime_min 근거가 부족합니다"

    def __init__(self, repo):
        self.repo = repo
        self.savings_estimate_service = SavingsEstimateService()

    def execute(self, store_id: str, period: str) -> DashboardSavingsEstimate:
        if period != "today":
            raise AppException(DashboardErrorCode.DASHBOARD_INVALID_PERIOD)

        inputs = self.repo.get_dashboard_savings_estimate_inputs(store_id, period)
        if inputs is None:
            raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)

        return self.savings_estimate_service.estimate(
            inputs,
            period=period,
            method=self.METHOD,
            basis=self.BASIS,
            insufficient_basis=self.INSUFFICIENT_BASIS,
        )
