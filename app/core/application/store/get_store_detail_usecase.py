"""매장 상세 조회 유스케이스.

목적: 대시보드용 매장 상세 정보를 조회하고, 존재하지 않으면 표준 에러로 변환한다.
핵심 책임:
  - StoreRepository 포트를 통해 대시보드 매장 상세를 가져온다.
  - 결과가 없으면 DASHBOARD_STORE_NOT_FOUND 도메인 에러로 승격시킨다.
주요 협력자:
  - 포트: StoreRepository.get_store_detail (실제 조회는 outbound 어댑터가 구현)
  - 크로스커팅: AppException / DashboardErrorCode (공통 에러 표현)
"""

from app.common.error import AppException, DashboardErrorCode
from app.core.ports.repositories.store_repository import StoreRepository


class GetStoreDetailUsecase:
    def __init__(self, store_repository: StoreRepository):
        self.store_repository = store_repository

    def execute(self, store_id: str):
        """매장 상세를 조회하고, 없으면 도메인 에러로 승격한다."""
        detail = self.store_repository.get_store_detail(store_id)
        # None을 그대로 반환하지 않고 에러로 승격 — 상위(inbound 어댑터)가 404 등으로
        # 일관되게 매핑할 수 있도록, '없음'을 이 조정 지점에서 명시적 실패로 확정한다.
        if detail is None:
            raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)
        return detail
