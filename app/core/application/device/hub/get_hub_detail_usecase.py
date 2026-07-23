"""허브 상세 조회 유스케이스."""

from uuid import UUID
from typing import Optional
from app.core.domain.services.device.hub_service import HubService
from app.core.ports.read_models.composite import HubWithNodesView


class GetHubDetailUsecase:
    """허브 상세 조회 유즈케이스.

    실행 흐름:
        1. store_id + hub_id로 허브 조회 (소속 노드 목록 포함)
        2. 없으면 None 반환 (라우터에서 404 처리)
    """

    def __init__(self, hub_service: HubService):
        self._hub_service = hub_service

    def execute(self, store_id: UUID, hub_id: UUID) -> Optional[HubWithNodesView]:
        # store_id를 함께 넘겨 매장 경계 밖 허브 조회를 원천 차단(테넌시 격리).
        # 미존재는 예외 대신 None으로 흘려 상위에서 404로 변환하게 둔다.
        return self._hub_service.get_detail(store_id, hub_id)
