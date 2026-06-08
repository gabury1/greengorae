from uuid import UUID
from typing import Optional
from app.core.domain.services.hub_service import HubService
from app.core.domain.models.composite import HubWithNodes

class GetHubDetailUsecase:
    """허브 상세 조회 유즈케이스.

    실행 흐름:
        1. store_id + hub_id로 허브 조회 (소속 노드 목록 포함)
        2. 없으면 None 반환 (라우터에서 404 처리)
    """

    def __init__(self, hub_service: HubService):
        self._hub_service = hub_service

    def execute(self, store_id: UUID, hub_id: UUID) -> Optional[HubWithNodes]:
        # 1. 허브 + 소속 노드 조회 (없으면 None)
        return self._hub_service.get_detail(store_id, hub_id)
