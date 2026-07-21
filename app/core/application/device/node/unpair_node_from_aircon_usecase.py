"""노드 페어링 해제 유스케이스."""

from uuid import UUID
from app.core.domain.services.device.node_service import NodeService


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
        # 검증·해제 로직 일체를 도메인 서비스에 위임 — 유스케이스는 절차 순서만 소유하고
        # 규칙(소속 불일치 시 NODE_NOT_FOUND로 은폐하는 판단)은 도메인에 둔다.
        self._node_service.unpair(node_id, aircon_id)
