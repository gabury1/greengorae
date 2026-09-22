"""인사이트 조회 포트(질의 계약) — 엔티티 하나로 답할 수 없는 집계만 진다."""

from typing import Protocol, runtime_checkable

from app.core.ports.contracts.insights import SavingsEstimateInputsView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class InsightsQueries(Protocol):
    """절감 추정 입력(활성 에어컨 수 + 판단 후보) 조회 계약."""

    def get_dashboard_savings_estimate_inputs(
        self,
        store_id: str,
        period: str,
    ) -> SavingsEstimateInputsView:
        """매장의 절감 추정 입력을 모아 반환한다.

        `candidates`는 현재 구현에서 항상 빈 리스트다(위 모듈 경고 참조) — 계약상
        비어 있을 수 있다는 뜻이지, 호출자가 빈 경우를 특별 취급할 필요는 없다.
        savings_estimate_service가 그 경우를 `insufficient_data`로 확정한다.

        Raises:
            AppException(StoreErrorCode.STORE_NOT_FOUND): store_id의
                매장이 존재하지 않을 때.
        """
        ...
