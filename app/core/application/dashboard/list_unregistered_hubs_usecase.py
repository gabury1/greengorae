from uuid import UUID
from app.core.domain.services.hub_service import HubService
from app.core.domain.models.device import Hub

class ListUnregisteredHubsUsecase:
    def __init__(self, hub_service: HubService):
        self._hub_service = hub_service

    def execute(self) -> list[Hub]:
        return self._hub_service.list_unregistered()
