from uuid import UUID
from app.core.domain.services.hub_service import HubService
from app.core.domain.models.device import Hub

class ListUnregisteredHubsUsecase:
    """미등록 허브 목록 조회 유즈케이스.

    실행 흐름:
        1. store_id가 NULL인 허브 전체 조회 (MQTT로 자동등록됐지만 매장 미배정)
    """

    def __init__(self, hub_service: HubService):
        self._hub_service = hub_service

    def execute(self) -> list[Hub]:
        # 1. 미등록(store_id=NULL) 허브 전체 조회
        return self._hub_service.list_unregistered()
