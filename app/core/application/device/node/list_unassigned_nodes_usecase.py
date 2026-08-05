"""미배정 노드 목록 조회 유스케이스."""

from uuid import UUID
from app.core.domain.services.device.node_service import NodeService
from app.core.application.device.result import NodeDetailResult


class ListUnassignedNodesUsecase:
    """미배정 노드 목록 조회 유즈케이스.

    실행 흐름:
        1. store_id 소속 허브의 노드 중 aircon_id가 NULL인 것만 조회

    이 레이어는 판정 규칙을 갖지 않는다 — "미배정"의 정의는 NodeService가 소유하고 여기선 호출만 한다.
    """

    def __init__(self, node_service: NodeService):
        # 도메인 서비스를 생성자 주입 — 구체 저장소가 아닌 서비스에 의존해 결합 최소화.
        self._node_service = node_service

    def execute(self, store_id: UUID) -> list[NodeDetailResult]:
        # 엔티티를 그대로 내보내지 않는다 — `install_note`·`setpoint_offset` 같은 내부
        # 필드가 늘 때 그것이 곧 API 계약이 된다(격자 §2).
        return [NodeDetailResult.of(node) for node in self._node_service.list_unassigned(store_id)]
