from uuid import UUID
from app.core.domain.services.hub_service import HubService
from app.core.domain.models.device import Hub

class ListHubsUsecase:
    """매장별 허브 목록 조회 유즈케이스.

    실행 흐름:
        1. store_id로 해당 매장에 등록된 모든 허브 조회
    """

    def __init__(self, hub_service: HubService):
        self._hub_service = hub_service

    def execute(self, store_id: UUID) -> list[Hub]:
        # 1. 매장 소속 허브 전체 조회
        return self._hub_service.list_by_store(store_id)
