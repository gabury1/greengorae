from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device import Hub, Node
from app.core.ports.device_repository import DeviceRepository


class DeviceRegistrationService:
    def __init__(self, repo: DeviceRepository):
        self.repo = repo

    def upsert_hub(self, mac_address: str) -> Hub:
        return self.repo.upsert_hub(mac_address, name=mac_address, firmware_version="unknown")

    def upsert_node(self, hub_mac: str, node_mac: str, node_type: str) -> Node:
        hub = self.repo.find_hub_by_mac(hub_mac)
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        return self.repo.upsert_node(hub.id, node_mac, node_type, firmware_version="unknown")
