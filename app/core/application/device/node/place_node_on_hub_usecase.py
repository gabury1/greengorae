"""application · Usecase — 관리자가 대장의 노드 한 대를 허브 밑에 배치한다."""

import logging
from datetime import datetime
from typing import Callable, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.hub.whitelist_publish import (
    HubWhitelistPublishResult,
    HubWhitelistPublishService,
)
from app.core.application.device.node.node_audit import emit_node_placement_audit
from app.core.application.device.result.node_detail_result import NodeDetailResult
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.values.hub_whitelist_report import HubWhitelistReport
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.domain.services.device.node_placement_service import NodePlacementService
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.store_scope import ANY_STORE

logger = logging.getLogger(__name__)


class PlaceNodeOnHubResult(BaseModel):
    """배치 응답 — `POST /stores/{store_id}/hubs/{hub_id}/nodes`."""

    model_config = ConfigDict(frozen=True)

    node: NodeDetailResult
    whitelist: HubWhitelistPublishResult
    # 다른 허브에서 옮겨왔을 때만 값이 있다. 새 배치·같은 허브 재배치면 None.
    moved_from_hub_id: Optional[UUID] = None
    # 옛 허브 발행 결과. 이게 실패하면 옛 허브에 노드가 남는다.
    moved_from_whitelist: Optional[HubWhitelistPublishResult] = None


class PlaceNodeOnHubUsecase:
    """대장의 노드 한 대를 허브 밑에 배치하고, 커밋 뒤 항상 발행한다."""

    def __init__(
        self,
        hub_repository: HubRepository,
        hub_whitelist_service: HubWhitelistService,
        node_placement_service: NodePlacementService,
        whitelist_publish_service: HubWhitelistPublishService,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.hub_repository = hub_repository
        self.hub_whitelist_service = hub_whitelist_service
        self.node_placement_service = node_placement_service
        self.whitelist_publish_service = whitelist_publish_service
        self.clock = clock

    async def execute(
        self, *, admin: DashboardSession, store_id: UUID, hub_id: UUID, mac_address: str
    ) -> PlaceNodeOnHubResult:
        """대장의 `mac_address` 를 그 허브 밑에 배치한다.

        1. 매장 경계 — 그 허브가 그 매장 것인가.
        2. 한도 — 허브가 마지막으로 보고한 capacity 에서(없으면 12).
        3. 원자 배치 — 판정은 `NodePlacementService.attach` 가 한다. 이동도 여기서 일어난다.
        4. 커밋 뒤 항상 발행 — 이동이었으면 옛 허브에도.
        5. 감사.
        6. 화면 모양으로 옮긴다.

        Raises:
            AppException: HUB_NOT_FOUND(404), 그 밖은 `NodePlacementService.attach` 가 던진 것.
        """
        # 1 매장 경계
        hub = self.hub_repository.find(store_id=store_id, hub_id=hub_id)
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

        # 2 한도
        raw_report, _observed_at = self.hub_repository.get_whitelist_report(hub_id=hub.id)
        limit = self.hub_whitelist_service.limit_for(HubWhitelistReport.from_raw(raw_report))

        # 3 원자 배치
        now = self.clock()
        outcome = self.node_placement_service.attach(
            store_id=store_id, hub_id=hub.id, mac_address=mac_address, limit=limit, now=now
        )
        node = outcome.node

        # 4 커밋 뒤 항상 발행 — 이미 커밋됐으니 한도 초과는 예외 대신 published=False 로.
        whitelist = await self.whitelist_publish_service.publish(hub=hub, after_commit=True)

        moved_from_whitelist: Optional[HubWhitelistPublishResult] = None
        if outcome.moved_from_hub_id is not None:
            # 옛 허브는 매장에서 떨어져 있을 수 있어 매장 조건 없이 찾는다.
            old_hub = self.hub_repository.find(store_id=ANY_STORE, hub_id=outcome.moved_from_hub_id)
            if old_hub is not None:
                moved_from_whitelist = await self.whitelist_publish_service.publish(
                    hub=old_hub, after_commit=True
                )
            else:
                now = self.clock()
                fallback_revision = int(now.timestamp())
                logger.warning(
                    "hub whitelist publish skipped after move: old hub not found",
                    extra={
                        "_obs": {
                            "event": "hub_whitelist_publish_skipped_hub_not_found",
                            "old_hub_id": str(outcome.moved_from_hub_id),
                        }
                    },
                )
                moved_from_whitelist = HubWhitelistPublishResult(
                    revision=fallback_revision, request_id=fallback_revision, published=False
                )

        # 5 감사
        emit_node_placement_audit(
            event="node_placed_on_hub",
            message="노드를 허브에 배치",
            admin=admin,
            hub_id=hub.id,
            node_id=node.id,
            mac_address=node.mac_address,
            moved_from_hub_id=(
                str(outcome.moved_from_hub_id) if outcome.moved_from_hub_id is not None else None
            ),
        )

        # 6 화면 모양
        return PlaceNodeOnHubResult(
            node=NodeDetailResult.of(node),
            whitelist=whitelist,
            moved_from_hub_id=outcome.moved_from_hub_id,
            moved_from_whitelist=moved_from_whitelist,
        )
