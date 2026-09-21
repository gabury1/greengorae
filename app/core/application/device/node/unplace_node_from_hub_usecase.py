"""application · Usecase — 관리자가 배치 실수를 되돌린다(허브에서 노드를 뗀다)."""

from datetime import datetime
from typing import Callable, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.node.node_audit import emit_node_placement_audit
from app.core.domain.models.device.values.hub_whitelist_publication import HubWhitelistPublication
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.domain.services.device.node_placement_service import NodePlacementService
from app.core.ports.repositories.hub_repository import HubRepository


class UnplaceNodeFromHubResult(BaseModel):
    """되돌리기 응답 — `DELETE /stores/{store_id}/hubs/{hub_id}/nodes/{node_id}`."""

    model_config = ConfigDict(frozen=True)

    node_id: UUID  # 뗀 노드.
    unpaired_aircon_id: Optional[UUID] = None  # 함께 끊긴 에어컨 페어링. 없었으면 None
    # 되돌리기가 커밋된 뒤 트리거한 발행 접수증. `published=False` 는 두 경우 —
    # 브로커 발행 실패, 또는 목록이 그새 한도를 넘어 커밋 뒤 처음 드러난
    # HUB_NODE_LIMIT_EXCEEDED 를 삼킨 경우(`publish` 의 `after_commit=True` 갈래).
    whitelist: HubWhitelistPublication


class UnplaceNodeFromHubUsecase:
    """배치 실수를 되돌리고, 커밋 뒤 항상 발행한다."""

    def __init__(
        self,
        hub_repository: HubRepository,
        node_placement_service: NodePlacementService,
        hub_whitelist_service: HubWhitelistService,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.hub_repository = hub_repository
        self.node_placement_service = node_placement_service
        self.hub_whitelist_service = hub_whitelist_service
        self.clock = clock

    async def execute(
        self, *, actor_member_id: str, store_id: UUID, hub_id: UUID, node_id: UUID
    ) -> UnplaceNodeFromHubResult:
        """그 허브 밑 노드 하나를 뗀다 — 행은 남고 허브 소속·에어컨 페어링이 비워진다.

        1. 매장 경계.
        2. 원자 되돌리기 — 판정은 도메인(`NodePlacementService.unplace`)이 진다.
        3. 커밋 뒤 항상 발행 — 목록에서 빠진 결과를 허브에 알린다.
        4. 감사 — 되돌린 뒤여야 "뗐다" 가 거짓이 되지 않는다.
        5. 화면 모양으로 옮긴다.

        Args:
            actor_member_id: 되돌리는 사람. 감사에 실린다. 세션 자체가 아니라
                식별자만 받는다 — 라우터가 세션에서 풀어 넘긴다.
            store_id: 그 허브가 속해야 하는 매장 — 경계.
            hub_id: 대상 허브.
            node_id: 뗄 노드.

        Returns:
            뗀 노드 id, 함께 끊긴 에어컨 페어링(있었다면), 그리고 되돌리기가 트리거한
            발행의 접수증.

        Raises:
            AppException: 허브가 없거나 남의 매장 것이면 HUB_NOT_FOUND(404). 그 허브의
                노드가 아니면 NODE_NOT_CONNECTED(404).
        """
        # 1 매장 경계.
        hub = self.hub_repository.find(store_id=store_id, hub_id=hub_id)
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

        # 2 원자 되돌리기 — 판정은 도메인(`NodePlacementService.unplace`)이 진다.
        now = self.clock()
        unplacement = self.node_placement_service.unplace(
            store_id=store_id, hub_id=hub.id, node_id=node_id, now=now
        )

        # 3 커밋 뒤 항상 발행 — 목록에서 빠진 결과를 허브에 알린다.
        # `after_commit=True` — 되돌리기는 이미 커밋됐다(위 2번). 노드가 빠지면 목록이
        # 줄어들 뿐이라 한도 초과가 새로 생길 일은 거의 없지만, 형제 유즈케이스(배치)와
        # 같은 안전장치를 든다.
        whitelist = await self.hub_whitelist_service.publish(hub=hub, now=self.clock(), after_commit=True)

        # 4 감사 — 되돌린 뒤여야 "뗐다" 가 거짓이 되지 않는다. sync·배치와 같은 발행
        #   필드(store_id·hub_mac·revision·published)를 함께 싣는다.
        emit_node_placement_audit(
            event="node_unplaced_from_hub",
            message="노드를 허브에서 되돌림",
            actor_member_id=actor_member_id,
            hub_id=hub.id,
            node_id=unplacement.node_id,
            mac_address=unplacement.mac_address,
            store_id=str(store_id),
            hub_mac=hub.mac_address,
            revision=whitelist.revision,
            published=whitelist.published,
            unpaired_aircon_id=(
                str(unplacement.unpaired_aircon_id) if unplacement.unpaired_aircon_id is not None else None
            ),
        )

        # 5 화면 모양으로 옮긴다.
        return UnplaceNodeFromHubResult(
            node_id=unplacement.node_id,
            unpaired_aircon_id=unplacement.unpaired_aircon_id,
            whitelist=whitelist,
        )
