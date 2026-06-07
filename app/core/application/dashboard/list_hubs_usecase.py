from uuid import UUID
from app.core.domain.services.hub_service import HubService
from app.core.domain.models.device import Hub

class ListHubsUsecase:
    def __init__(self, hub_service: HubService):
        self._hub_service = hub_service

    def execute(self, store_id: UUID) -> list[Hub]:
        return self._hub_service.list_by_store(store_id)
