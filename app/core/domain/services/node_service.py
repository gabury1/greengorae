import logging
from uuid import UUID

from app.common.error import AppException, DashboardErrorCode
from app.core.domain.models.device import Node
from app.core.ports.device_repository import DeviceRepository

logger = logging.getLogger(__name__)


class NodeService:
    def __init__(self, repo: DeviceRepository):
        self.repo = repo

    def validate_for_pairing(self, node_id: UUID, aircon_id: UUID, expected_type: str) -> Node:
        node = self.repo.find_node(node_id)
        if node is None:
            raise AppException(DashboardErrorCode.NODE_NOT_FOUND)

        if node.node_type != expected_type:
            raise AppException(DashboardErrorCode.NODE_TYPE_MISMATCH)

        aircon = self.repo.find_aircon_by_id(aircon_id)
        if aircon is None:
            raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
        hub = self.repo.find_hub(aircon.store_id, node.hub_id)
        if hub is None:
            raise AppException(DashboardErrorCode.NODE_NOT_IN_STORE)

        if node.aircon_id is not None and node.aircon_id != aircon_id:
            raise AppException(DashboardErrorCode.NODE_ALREADY_PAIRED)

        return node

    def pair(self, node_id: UUID, aircon_id: UUID) -> None:
        self.repo.update_node_aircon(node_id, aircon_id)
        logger.info(
            "노드 페어링",
            extra={"_obs": {
                "event": "node_paired",
                "log_group": "audit",
                "payload": {
                    "node_id": str(node_id),
                    "aircon_id": str(aircon_id),
                },
            }},
        )

    def unpair(self, node_id: UUID, aircon_id: UUID) -> None:
        node = self.repo.find_node(node_id)
        if node is None:
            raise AppException(DashboardErrorCode.NODE_NOT_FOUND)
        if node.aircon_id != aircon_id:
            raise AppException(DashboardErrorCode.NODE_NOT_FOUND)
        self.repo.update_node_aircon(node_id, None)

    def unpair_slot(self, aircon_id: UUID, node_type: str) -> None:
        existing = self.repo.find_node_by_aircon_and_type(aircon_id, node_type)
        if existing is not None:
            self.repo.update_node_aircon(existing.id, None)

    def unpair_all(self, aircon_id: UUID) -> int:
        return self.repo.clear_nodes_by_aircon(aircon_id)

    def list_unassigned(self, store_id: UUID) -> list[Node]:
        return self.repo.find_unassigned_nodes(store_id)
