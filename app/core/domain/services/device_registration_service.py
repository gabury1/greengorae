from app.core.domain.models.device import Hub, Node
from app.core.ports.device_repository import DeviceRepository


class DeviceRegistrationService:
    def __init__(self, repo: DeviceRepository):
        self.repo = repo

    def upsert_hub(self, mac_address: str) -> Hub:
        raise NotImplementedError

    def upsert_node(self, hub_mac: str, node_mac: str, node_type: str) -> Node:
        raise NotImplementedError
