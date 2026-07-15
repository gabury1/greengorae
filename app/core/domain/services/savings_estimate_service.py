from app.core.domain.models import DashboardSavingsEstimate, DashboardSavingsEstimateInputs


class SavingsEstimateService:
    """절감 kWh 정본 산식.

    ACK 된 자동제어 판단(avoided_runtime_min)과 후보(에어컨)별 rated_kw로
    개별 계산한 뒤 합산한다 — 후보별 실제 rated_kw 편차를 반영하지 못하는
    '균일 평균값 × 대수' 방식은 폐기 대상(D1).
    """

    SAVING_ACTIONS = {"COOL_OFF", "FAN_ONLY"}

    def estimate(
        self,
        inputs: DashboardSavingsEstimateInputs,
        *,
        period: str,
        method: str,
        basis: str,
        insufficient_method: str | None = None,
        insufficient_basis: str,
    ) -> DashboardSavingsEstimate:
        candidates = [
            candidate
            for candidate in inputs.candidates
            if candidate.decided_action in self.SAVING_ACTIONS
        ]

        if not candidates or any(
            candidate.avoided_runtime_min is None or candidate.rated_kw is None
            for candidate in candidates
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
            method=method,
            basis=basis,
            is_metered=False,
        )
