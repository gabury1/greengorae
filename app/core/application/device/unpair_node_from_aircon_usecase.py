from uuid import UUID
from app.core.domain.services.node_service import NodeService

class UnpairNodeFromAirconUsecase:
    """노드 페어링 해제 유즈케이스.

    실행 흐름:
        1. 노드 조회 — 없으면 NODE_NOT_FOUND 에러
        2. 노드의 aircon_id가 요청과 불일치하면 NODE_NOT_FOUND 에러 (소속 검증)
        3. 노드의 aircon_id를 NULL로 변경
    """

    def __init__(self, node_service: NodeService):
        self._node_service = node_service

    def execute(self, node_id: UUID, aircon_id: UUID) -> None:
        # 1~3. 노드 소속 검증 → 배정 해제
        self._node_service.unpair(node_id, aircon_id)
