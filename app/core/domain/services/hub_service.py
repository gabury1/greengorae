from uuid import UUID

from app.core.domain.models.device import Hub
from app.core.domain.models.composite import HubWithNodes
from app.core.ports.device_repository import DeviceRepository


class HubService:
    def __init__(self, repo: DeviceRepository):
        self.repo = repo

    def register(self, mac_address: str, store_id: UUID, name: str) -> Hub:
        raise NotImplementedError

    def unregister(self, hub_id: UUID, store_id: UUID) -> int:
        raise NotImplementedError

    def get_detail(self, store_id: UUID, hub_id: UUID) -> HubWithNodes | None:
        raise NotImplementedError

    def list_by_store(self, store_id: UUID) -> list[Hub]:
        raise NotImplementedError

    def list_unregistered(self) -> list[Hub]:
        raise NotImplementedError
