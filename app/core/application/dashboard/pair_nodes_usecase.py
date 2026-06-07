from uuid import UUID
from app.core.domain.services.node_service import NodeService

class PairNodesUsecase:
    def __init__(self, node_service: NodeService):
        self._node_service = node_service

    def execute(self, aircon_id: UUID, nodes: list[dict]) -> None:
        """nodes: list of {node_type: str, node_id: UUID}"""
        raise NotImplementedError
