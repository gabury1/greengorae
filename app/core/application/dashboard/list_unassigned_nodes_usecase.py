from uuid import UUID
from app.core.domain.services.node_service import NodeService
from app.core.domain.models.device import Node

class ListUnassignedNodesUsecase:
    def __init__(self, node_service: NodeService):
        self._node_service = node_service

    def execute(self, store_id: UUID) -> list[Node]:
        return self._node_service.list_unassigned(store_id)
