"""에어컨 삭제 유스케이스."""

from uuid import UUID
from app.core.domain.services.device.aircon_service import AirconService
from app.core.domain.services.device.node_service import NodeService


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
        """에어컨에 배정된 노드를 전부 해제한 뒤 에어컨을 삭제한다.

        Returns:
            해제된 노드 수.
        """
        # store_id를 조회 조건에 함께 넘겨, 남의 매장 에어컨 삭제 시도를 여기서 차단
        # (get_detail이 None이면 이 매장 소유가 아니거나 존재하지 않음 → 삭제 진행 안 함)
        detail = self._aircon_service.get_detail(store_id, aircon_id)
        if detail is None:
            # 에러 심볼을 함수 지역에서 import — 핵심 협력자가 아닌 예외 경로라 상단 오염 회피
            from app.common.error import AppException, DashboardErrorCode

            raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
        # 삭제보다 노드 해제를 먼저 — nodes.aircon_id FK가 ondelete=NO ACTION이라
        # (migrations/20260606_0001_mvp_schema.py) 노드가 붙어 있으면 삭제가 거부된다.
        # 고아가 남는 게 아니라 IntegrityError로 막히는 것 — 순서가 곧 성공 조건이다.
        count = self._node_service.unpair_all(aircon_id)
        self._aircon_service.delete(store_id, aircon_id)
        return count
