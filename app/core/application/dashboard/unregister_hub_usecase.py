from uuid import UUID
from app.core.domain.services.hub_service import HubService

class UnregisterHubUsecase:
    def __init__(self, hub_service: HubService):
        self._hub_service = hub_service

    def execute(self, hub_id: UUID, store_id: UUID) -> int:
        """Returns number of unpaired nodes."""
        return self._hub_service.unregister(hub_id, store_id)
