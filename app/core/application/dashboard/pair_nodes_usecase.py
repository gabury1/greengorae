from uuid import UUID
from app.core.domain.services.node_service import NodeService

class PairNodesUsecase:
    def __init__(self, node_service: NodeService):
        self._node_service = node_service

    def execute(self, aircon_id: UUID, nodes: list[dict]) -> None:
        """nodes: list of {node_type: str, node_id: UUID}"""
        for item in nodes:
            node_type = item["node_type"]
            node_id = item["node_id"]
            self._node_service.validate_for_pairing(node_id, aircon_id, node_type)
            self._node_service.unpair_slot(aircon_id, node_type)
            self._node_service.pair(node_id, aircon_id)
