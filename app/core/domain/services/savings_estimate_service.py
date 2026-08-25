"""domain · Service — 절감 kWh는 후보별 실제 rated_kw로만 계산한다.

절감 kWh 정본 산식이다. ACK 된 자동제어 판단(avoided_runtime_min)이 있고 decided_action 이
SAVING_ACTIONS(COOL_OFF·FAN_ONLY)에 속하는 후보만 골라, 후보(에어컨)별 rated_kw 로 개별
계산한 뒤 합산한다 — 후보별 실제 rated_kw 편차를 반영하지 못하는 '균일 평균값 × 대수'
방식은 폐기 대상(D1)이라 쓰지 않는다. avoided_runtime_min·rated_kw 중 하나라도 없는 후보가
섞이면 확신도를 insufficient_data 로 낮춰 반환한다.
period·method·basis 같은 표시용 메타는 호출자가 정한 값을 그대로 실어 나를 뿐 그 의미는 정하지
않고, is_metered는 항상 False로 고정 — 실측 계량과의 구분은 이 서비스가 아니라 호출자 몫이다.
주입 포트가 없다 — 재료는 조회 계약(`SavingsEstimateInputsView`)으로 통째로 들어오고,
그 포트를 쥐는 것은 호출자다.
"""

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
