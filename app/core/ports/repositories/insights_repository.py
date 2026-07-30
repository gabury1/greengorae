"""InsightsRepository 포트 — 절감 추정이 쓰는 집계 입력 조회 계약.

목적: 절감 추정 입력 조회를 God 저장소(SensorRepository)에서 떼어내, insights가
      자기 계약으로 소유하는 독립 driven 포트로 둔다.
주요 협력자:
  · 구현체 PostgresInsightsRepository (outbound 어댑터).
  · GetStoreStatusSnapshotUsecase(홈 화면 절감 조각) — 유일한 소비자.
  · app.core.ports.contracts.dashboard.SavingsEstimateInputsView (반환 read model).

⚠️ 지금 `candidates`는 항상 비어 있다 — 근거를 대던 자동제어 판단 이력이 없다.
   그래서 SavingsEstimateService는 언제나 `insufficient_data`를 낸다. 이 계약을
   남겨둔 이유는 **응답 형태를 유지**하기 위해서다(모바일 홈이 이 조각을 읽는다).
   절감을 되살리려면 이 포트가 아니라 **근거를 만드는 쪽(자동제어)**을 먼저 붙여라.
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

        `candidates`는 현재 구현에서 항상 빈 리스트다(위 모듈 경고 참조) — 계약상
        비어 있을 수 있다는 뜻이지, 호출자가 빈 경우를 특별 취급할 필요는 없다.
        SavingsEstimateService가 그 경우를 `insufficient_data`로 확정한다.

        Raises:
            AppException(StoreErrorCode.DASHBOARD_STORE_NOT_FOUND): store_id의
                매장이 존재하지 않을 때.
        """
        ...
