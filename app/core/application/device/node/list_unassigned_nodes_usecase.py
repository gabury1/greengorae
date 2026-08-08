"""application · Usecase — 매장 안에서 아직 에어컨에 안 붙은 노드 전부를 화면 모양으로 낸다.

대시보드가 페어링 대상 노드를 고를 수 있게 미배정 목록을 화면 계약으로 옮긴다.

- `NodeService`(미배정 노드 조회)를 매장 경계로 불러 화면 모양으로 옮긴다.
- 규칙은 짓지 않는다 — "미배정"의 정의(`aircon_id`가 NULL)는 `NodeService`가 소유한다.
"""

from uuid import UUID
from app.core.domain.services.device.node_service import NodeService
from app.core.application.device.result.node_detail_result import NodeDetailResult


class ListUnassignedNodesUsecase:
    """매장 안에서 아직 에어컨에 안 붙은 노드 전부를 화면 모양으로 낸다."""

    def __init__(self, node_service: NodeService):
        self.node_service = node_service

    def execute(self, store_id: UUID) -> list[NodeDetailResult]:
        """1. 매장 소속 허브의 노드 중 에어컨 미배정인 것만 조회한다(`NodeService`).
        2. 한 대씩 화면 계약으로 옮긴다.

        2가 필요한 이유는 엔티티를 그대로 내보내면 `install_note`·`setpoint_offset`
        같은 내부 필드가 늘 때 그것이 곧 API 계약이 되기 때문이다(격자 §2).

        Args:
            store_id: 목록의 경계가 되는 매장.

        Returns:
            미배정 노드 상세의 목록. 전부 배정돼 있으면 빈 목록이며 정상이다.
        """
        return [NodeDetailResult.of(node) for node in self.node_service.list_unassigned(store_id)]
