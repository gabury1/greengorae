"""미배정 노드 목록 조회 유스케이스."""

from uuid import UUID
from app.core.domain.services.device.node_service import NodeService
from app.core.domain.models.device import Node


class ListUnassignedNodesUsecase:
    """미배정 노드 목록 조회 유즈케이스.

    실행 흐름:
        1. store_id 소속 허브의 노드 중 aircon_id가 NULL인 것만 조회
    """

    def __init__(self, node_service: NodeService):
        # 도메인 서비스를 생성자 주입 — 구체 저장소가 아닌 서비스에 의존해 결합 최소화.
        self._node_service = node_service

    def execute(self, store_id: UUID) -> list[Node]:
        # 1. 해당 매장의 미배정 노드 조회 — 판정 규칙은 서비스에 있고 여기선 호출만 위임.
        return self._node_service.list_unassigned(store_id)
