from uuid import UUID
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.services.node_service import NodeService

class DeleteAirconUsecase:
    def __init__(self, node_service: NodeService, aircon_service: AirconService):
        self._node_service = node_service
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, aircon_id: UUID) -> int:
        """Returns number of unpaired nodes."""
        # 매장 소속 검증 먼저 (크로스 테넌트 방지)
        detail = self._aircon_service.get_detail(store_id, aircon_id)
        if detail is None:
            from app.common.error import AppException, DashboardErrorCode
            raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
        count = self._node_service.unpair_all(aircon_id)
        self._aircon_service.delete(store_id, aircon_id)
        return count
