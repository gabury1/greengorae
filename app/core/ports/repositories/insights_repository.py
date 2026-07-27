"""InsightsRepository 포트 — 절감 추정이 쓰는 집계 입력 조회 계약.

목적: 절감 추정 입력 조회를 God 저장소(SensorRepository)에서 떼어내, insights가
      자기 계약으로 소유하는 독립 driven 포트로 둔다.
주요 협력자:
  · 구현체 PostgresInsightsRepository (outbound 어댑터).
  · GetSavingsEstimateUsecase(대시보드 절감) · GetStoreStatusSnapshotUsecase(홈 화면 절감 조각).
  · app.core.ports.contracts.dashboard.SavingsEstimateInputsView (반환 read model).
"""

from typing import Protocol

from app.core.ports.contracts.dashboard import SavingsEstimateInputsView


class InsightsRepository(Protocol):
    """절감 추정 입력(활성 에어컨 수 + 판단 후보) 조회 계약."""

    def get_dashboard_savings_estimate_inputs(
        self,
        store_id: str,
        period: str,
    ) -> SavingsEstimateInputsView:
        """매장의 절감 추정 입력을 모아 반환한다.

        Raises:
            AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND): store_id의
                매장이 존재하지 않을 때.
        """
        ...
