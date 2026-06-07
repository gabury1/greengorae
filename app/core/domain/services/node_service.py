from uuid import UUID

from app.core.domain.models.device import Node
from app.core.ports.device_repository import DeviceRepository


class NodeService:
    def __init__(self, repo: DeviceRepository):
        self.repo = repo

    def validate_for_pairing(self, node_id: UUID, aircon_id: UUID, expected_type: str) -> Node:
        raise NotImplementedError

    def pair(self, node_id: UUID, aircon_id: UUID) -> None:
        raise NotImplementedError

    def unpair(self, node_id: UUID, aircon_id: UUID) -> None:
        raise NotImplementedError

    def unpair_slot(self, aircon_id: UUID, node_type: str) -> None:
        raise NotImplementedError

    def unpair_all(self, aircon_id: UUID) -> int:
        raise NotImplementedError

    def list_unassigned(self, store_id: UUID) -> list[Node]:
        raise NotImplementedError
