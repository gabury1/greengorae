from uuid import UUID
from app.core.domain.services.node_service import NodeService

class UnpairNodeUsecase:
    def __init__(self, node_service: NodeService):
        self._node_service = node_service

    def execute(self, node_id: UUID, aircon_id: UUID) -> None:
        self._node_service.unpair(node_id, aircon_id)
