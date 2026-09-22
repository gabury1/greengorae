"""domain · Service — 절감 kWh는 후보별 실제 rated_kw로만 계산한다."""

from app.core.domain.models import DashboardSavingsEstimate
from app.core.ports.contracts.insights import SavingsEstimateInputsView

SAVING_ACTIONS = {"COOL_OFF", "FAN_ONLY"}


class SavingsEstimateService:
    """ACK 된 자동제어 판단에서 절감 kWh 추정을 낸다."""

    def estimate(
        self,
        inputs: SavingsEstimateInputsView,
        *,
        period: str,
        method: str,
        basis: str,
        insufficient_method: str | None = None,
        insufficient_basis: str,
    ) -> DashboardSavingsEstimate:
        candidates = [
            candidate for candidate in inputs.candidates if candidate.decided_action in SAVING_ACTIONS
        ]

        if not candidates or any(
            candidate.avoided_runtime_min is None or candidate.rated_kw is None for candidate in candidates
        ):
            return DashboardSavingsEstimate(
                period=period,
                estimated_kwh=None,
                avoided_runtime_min=None,
                assumed_power_kw=None,
                ac_count=inputs.active_ac_count,
                confidence="insufficient_data",
                method=insufficient_method if insufficient_method is not None else method,
                basis=insufficient_basis,
                is_metered=False,
            )

        avoided_runtime_min = sum(candidate.avoided_runtime_min or 0 for candidate in candidates)
        assumed_power_kw = sum(candidate.rated_kw or 0 for candidate in candidates)
        estimated_kwh = sum(
            (candidate.avoided_runtime_min or 0) / 60 * (candidate.rated_kw or 0) for candidate in candidates
        )

        return DashboardSavingsEstimate(
            period=period,
            estimated_kwh=round(estimated_kwh, 4),
            avoided_runtime_min=avoided_runtime_min,
            assumed_power_kw=round(assumed_power_kw, 4),
            ac_count=inputs.active_ac_count,
            confidence="low",
            method=method,
            basis=basis,
            is_metered=False,
        )
