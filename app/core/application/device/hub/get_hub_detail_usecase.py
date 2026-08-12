"""application · Usecase — 허브 상세를 조회한다."""

from typing import Optional
from uuid import UUID

from app.core.application.device.result.composite_result import HubWithNodesResult
from app.core.domain.services.device.hub_service import HubService


class GetHubDetailUsecase:
    """허브 한 대와 그 밑 노드 목록을 화면 모양으로 낸다."""

    def __init__(self, hub_service: HubService):
        self.hub_service = hub_service

    def execute(self, store_id: UUID, hub_id: UUID) -> Optional[HubWithNodesResult]:
        """허브 한 대의 상세를 소속 노드 목록과 함께 화면 모양으로 낸다.

        1. 매장 경계 안에서 허브와 소속 노드를 조회한다.
        2. 없으면 None 을 그대로 낸다 — 라우터가 404 로 옮긴다.
        3. 있으면 결과 타입으로 옮긴다.

        `store_id` 를 함께 넘기는 것이 테넌시 격리다 — 허브 id 만으로 조회하면
        남의 매장 허브가 그대로 응답이 된다.

        Args:
            store_id: 매장 경계.
            hub_id: 조회할 허브.

        Returns:
            허브 상세와 노드 목록. 그 매장에 없는 허브면 None.
        """
        view = self.hub_service.get_detail(store_id, hub_id)
        return HubWithNodesResult.of(view) if view is not None else None
