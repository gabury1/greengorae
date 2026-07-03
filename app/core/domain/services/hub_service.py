from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.device import Hub
from app.core.domain.models.composite import HubWithNodes
from app.core.ports.device_repository import DeviceRepository


class HubService:
    def __init__(self, repo: DeviceRepository):
        self.repo = repo

    def register(self, mac_address: str, store_id: UUID, name: str) -> Hub:
        hub = self.repo.find_hub_by_mac(mac_address)
        if hub is None:
            raise AppException(DashboardErrorCode.HUB_NOT_UNREGISTERED)
        if hub.store_id is not None:
            raise AppException(DashboardErrorCode.HUB_ALREADY_REGISTERED)
        self.repo.update_hub_store(hub.id, store_id)
        self.repo.update_hub_name(hub.id, name)
        return hub.model_copy(update={"store_id": store_id, "name": name})

    def unregister(self, hub_id: UUID, store_id: UUID) -> int:
        hub = self.repo.find_hub(store_id, hub_id)
        if hub is None:
            raise AppException(DashboardErrorCode.HUB_NOT_FOUND)
        count = self.repo.clear_nodes_aircon_by_hub(hub_id)
        self.repo.update_hub_store(hub_id, None)
        return count

    def get_detail(self, store_id: UUID, hub_id: UUID) -> HubWithNodes | None:
        return self.repo.find_hub_with_nodes(store_id, hub_id)

    def list_by_store(self, store_id: UUID) -> list[Hub]:
        return self.repo.find_hubs_by_store(store_id)

    def get_by_id(self, hub_id: UUID) -> Hub | None:
        return self.repo.find_hub_by_id(hub_id)

    def list_unregistered(self) -> list[Hub]:
        return self.repo.find_unregistered_hubs()
