from uuid import UUID
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.services.node_service import NodeService

class DeleteAirconUsecase:
    """에어컨 삭제 유즈케이스.

    실행 흐름:
        1. 해당 store에 에어컨이 실제로 존재하는지 검증 (크로스 테넌트 방지)
        2. 에어컨에 배정된 모든 노드의 aircon_id를 NULL로 해제
        3. 에어컨 레코드를 hard delete
        4. 해제된 노드 수를 반환
    """

    def __init__(self, node_service: NodeService, aircon_service: AirconService):
        self._node_service = node_service
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, aircon_id: UUID) -> int:
        """Returns number of unpaired nodes."""
        # 1. 매장 소속 검증 (크로스 테넌트 방지)
        detail = self._aircon_service.get_detail(store_id, aircon_id)
        if detail is None:
            from app.common.error import AppException, DashboardErrorCode
            raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
        # 2. 에어컨에 배정된 모든 노드 해제
        count = self._node_service.unpair_all(aircon_id)
        # 3. 에어컨 삭제
        self._aircon_service.delete(store_id, aircon_id)
        # 4. 해제된 노드 수 반환
        return count
