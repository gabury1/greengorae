from uuid import UUID
from app.core.domain.services.hub_service import HubService
from app.core.domain.models.device import Hub

class RegisterHubUsecase:
    def __init__(self, hub_service: HubService):
        self._hub_service = hub_service

    def execute(self, mac_address: str, store_id: UUID, name: str) -> Hub:
        return self._hub_service.register(mac_address, store_id, name)
