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
    """배치 응답 — `POST /stores/{store_id}/hubs/{hub_id}/nodes`.

    `moved_from_hub_id` 는 같은 매장의 다른 허브에서 옮겨온 경우에만 그 옛 허브를
    싣는다. 새 배치·같은 허브 재배치(멱등)면 `None` 이다.

    `moved_from_whitelist` 는 옛 허브 발행의 접수증이다 — 새 허브 발행이 성공해도
    옛 허브 발행이 브로커 장애나 한도 초과로 실패하면 그 노드가 옛 허브에 여전히
    남을 수 있으므로, 이동일 때만 값을 실어 응답만 보고는 모르는 상태를 없앤다.
    """

    model_config = ConfigDict(frozen=True)

    node: NodeDetailResult
    whitelist: HubWhitelistPublishResult
    moved_from_hub_id: Optional[UUID] = None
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
        2. 한도 — 허브가 마지막으로 보고한 capacity 에서(없으면 하드 상한 12).
        3. 원자 배치 — 판정은 도메인(`NodePlacementService.attach`)이 진다. 같은 매장의
           다른 허브에, 또는 **어느 매장에도 안 속한 허브**에 있었다면 여기서 옮겨진다.
        4. 커밋 뒤 항상 발행 — 같은 허브 재배치(멱등)여도 예외 없다. 이동이었으면
           **옛 허브에도** 발행한다(그 노드가 빠진 목록을 알려야 한다) — 옛 허브는
           매장 경계 없이(`ANY_STORE`) 다시 찾는다(무소속일 수 있어서).
        5. 감사 — 배치 뒤여야 "붙었다" 가 거짓이 되지 않는다. 이동이면 옛 허브도 싣는다.
        6. 화면 모양으로 옮긴다.

        Args:
            admin: 배치하는 관리자. `member_id` 가 감사에 실린다.
            store_id: 그 허브가 속해야 하는 매장 — 경계.
            hub_id: 배치 대상 허브.
            mac_address: 배치할 노드의 MAC. `PlaceNodeOnHubRequest` 의 validator 가
                이미 canonical 대문자 콜론 표기로 접어 넘긴다(하이픈 표기 포함) — 이
                유즈케이스는 그 결과를 그대로 받을 뿐 스스로 정규화하지 않는다.

        Returns:
            배치된(이미 그 허브 밑이던, 또는 같은 매장·무소속 허브에서 옮겨온) 노드의
            화면 모양, 그 배치가 트리거한 발행의 접수증(대상 허브 것), 이동이었다면
            옛 허브 id 와 그 옛 허브 발행의 접수증(`moved_from_whitelist`, 실패해도
            숨지 않는다).

        Raises:
            AppException: 허브가 없거나 남의 매장 것이면 HUB_NOT_FOUND(404). 그 밖은
                `NodePlacementService.attach` 가 던지는 것을 그대로 올린다 —
                DEVICE_NOT_REGISTERED(404) · DEVICE_RETIRED(409) · DEVICE_TYPE_MISMATCH
                (409) · **다른 매장**의 다른 허브에 있으면 NODE_PLACED_ON_OTHER_HUB(409)
                · HUB_NODE_LIMIT_EXCEEDED(409) · NODE_PLACEMENT_CONFLICT(409).
        """
        # 1 매장 경계 — 그 허브가 그 매장 것인가.
        hub = self.hub_repository.find(store_id=store_id, hub_id=hub_id)
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

        # 2 한도 — 허브가 마지막으로 보고한 capacity 에서(없으면 하드 상한 12).
        raw_report, _observed_at = self.hub_repository.get_whitelist_report(hub_id=hub.id)
        limit = self.hub_whitelist_service.limit_for(HubWhitelistReport.from_raw(raw_report))

        # 3 원자 배치 — 판정은 도메인(`NodePlacementService.attach`)이 진다.
        now = self.clock()
        outcome = self.node_placement_service.attach(
            store_id=store_id, hub_id=hub.id, mac_address=mac_address, limit=limit, now=now
        )
        node = outcome.node

        # 4 커밋 뒤 항상 발행 — 같은 허브 재배치(멱등)여도 예외 없다.
        # `after_commit=True` — 배치는 이미 커밋됐다(위 3번). 이 발행 단계에서 처음
        # 드러난 HUB_NODE_LIMIT_EXCEEDED 를 예외로 올리면 "행은 생겼는데 응답은 실패"가
        # 된다.
        whitelist = await self.whitelist_publish_service.publish(hub=hub, after_commit=True)

        # 이동이었으면 옛 허브에도 발행한다(그 노드가 빠진 목록).
        # 한도 판정은 필요 없다 — 노드가 빠져 목록이 줄어들 뿐이다.
        moved_from_whitelist: Optional[HubWhitelistPublishResult] = None
        if outcome.moved_from_hub_id is not None:
            # 옛 허브가 매장에서 이미 떨어져 있을 수 있다(`HubService.unassign`,
            # `hubs.store_id IS NULL`). 도메인(`decide`)이 그 경우도 이동으로
            # 판정했으므로(같은 매장 or 무소속), 여기서 `store_id` 로 다시 걸러
            # 찾으면 무소속 옛 허브가 그 필터에 안 걸려 조용히 `None` 이 되고
            # 발행이 건너뛰어진다 — 허브는 매장과 무관하게 MQTT 로 연결돼 있으므로
            # 매장 경계 없이(`ANY_STORE`) 다시 찾는다. 매장 경계는 이미 도메인이
            # 판정을 끝낸 뒤라(같은 매장이거나 무소속만 이 갈래에 온다) 여기서 다시
            # 재는 것이 아니다 — "발행 대상을 못 찾는" 사고를 막을 뿐이다.
            old_hub = self.hub_repository.find(store_id=ANY_STORE, hub_id=outcome.moved_from_hub_id)
            if old_hub is not None:
                moved_from_whitelist = await self.whitelist_publish_service.publish(
                    hub=old_hub, after_commit=True
                )
            else:
                # 옛 허브를 다시 못 찾아 발행을 건너뛴 것도 "몰랐다" 로 남기지
                # 않는다. 실무에서 이 갈래는 거의 안 온다(허브 행은 안 지운다) —
                # 그래도 조용히 삼키지 않는다.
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

        # 5 감사 — 배치 뒤여야 "붙었다" 가 거짓이 되지 않는다. 이동이면 옛 허브도 싣는다.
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

        # 6 화면 모양으로 옮긴다.
        return PlaceNodeOnHubResult(
            node=NodeDetailResult.of(node),
            whitelist=whitelist,
            moved_from_hub_id=outcome.moved_from_hub_id,
            moved_from_whitelist=moved_from_whitelist,
        )
