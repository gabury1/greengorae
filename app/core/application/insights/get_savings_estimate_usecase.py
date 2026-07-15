from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models import DashboardSavingsEstimate


class GetSavingsEstimateUsecase:
    SAVING_ACTIONS = {"COOL_OFF", "FAN_ONLY"}
    METHOD = "control_decision_reasoning_based"

    def __init__(self, repo):
        self.repo = repo

    def execute(self, store_id: str, period: str):
        if period != "today":
            raise AppException(DashboardErrorCode.DASHBOARD_INVALID_PERIOD)

        inputs = self.repo.get_dashboard_savings_estimate_inputs(store_id, period)
        if inputs is None:
            raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)

        candidates = [
            candidate
            for candidate in inputs.candidates
            if candidate.decided_action in self.SAVING_ACTIONS
        ]
        if not candidates:
            return self._insufficient(period, inputs.active_ac_count)

        if any(
            candidate.avoided_runtime_min is None or candidate.rated_kw is None
            for candidate in candidates
        ):
            return self._insufficient(period, inputs.active_ac_count)

        avoided_runtime_min = sum(candidate.avoided_runtime_min or 0 for candidate in candidates)
        assumed_power_kw = sum(candidate.rated_kw or 0 for candidate in candidates)
        estimated_kwh = sum(
            (candidate.avoided_runtime_min or 0) / 60 * (candidate.rated_kw or 0)
            for candidate in candidates
        )

        return DashboardSavingsEstimate(
            period=period,
            estimated_kwh=round(estimated_kwh, 4),
            avoided_runtime_min=avoided_runtime_min,
            assumed_power_kw=round(assumed_power_kw, 4),
            ac_count=inputs.active_ac_count,
            confidence="low",
            method=self.METHOD,
            basis="ACK 된 자동제어 판단의 avoided_runtime_min과 에어컨 rated_kw 기준 추정",
            is_metered=False,
        )

    def _insufficient(self, period: str, ac_count: int) -> DashboardSavingsEstimate:
        return DashboardSavingsEstimate(
            period=period,
            estimated_kwh=None,
            avoided_runtime_min=None,
            assumed_power_kw=None,
            ac_count=ac_count,
            confidence="insufficient_data",
            method=self.METHOD,
            basis="ACK 된 자동제어 판단 또는 avoided_runtime_min 근거가 부족합니다",
            is_metered=False,
        )
