from uuid import UUID
from typing import Optional
from app.core.domain.services.hub_service import HubService
from app.core.domain.models.composite import HubWithNodes

class GetHubDetailUsecase:
    def __init__(self, hub_service: HubService):
        self._hub_service = hub_service

    def execute(self, store_id: UUID, hub_id: UUID) -> Optional[HubWithNodes]:
        return self._hub_service.get_detail(store_id, hub_id)
