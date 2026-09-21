"""application · Usecase — 관리자가 대장의 노드 한 대를 허브 밑에 배치한다."""

from datetime import datetime
from typing import Callable, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.node.node_audit import emit_node_placement_audit
from app.core.application.device.result.node_detail_result import NodeDetailResult
from app.core.domain.models.device.values.hub_whitelist_publication import HubWhitelistPublication
from app.core.domain.services.device.hub_whitelist_service import HubWhitelistService
from app.core.domain.services.device.node_placement_service import NodePlacementService
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.store_scope import ANY_STORE


class PlaceNodeOnHubResult(BaseModel):
    """배치 응답 — `POST /stores/{store_id}/hubs/{hub_id}/nodes`."""

    model_config = ConfigDict(frozen=True)

    node: NodeDetailResult  # 배치된(또는 이동된) 노드의 화면 모양.
    # 새 허브(target)에 대한 발행 접수증. `published=False` 는 두 경우 — 브로커
    # 발행 실패, 또는 목록이 그새 한도를 넘어 커밋 뒤 처음 드러난
    # HUB_NODE_LIMIT_EXCEEDED 를 삼킨 경우(`publish` 의 `after_commit=True` 갈래).
    whitelist: HubWhitelistPublication
    # 다른 허브에서 옮겨왔을 때만 값이 있다. 새 배치·같은 허브 재배치면 None.
    moved_from_hub_id: Optional[UUID] = None
    # 옛 허브 발행 결과. 이게 실패하면 옛 허브에 노드가 남는다. `whitelist` 와 같은 두
    # 경우에 더해, 옛 허브 자체를 재조회에서 못 찾은 경우(`skip_publish`)도 여기 온다.
    moved_from_whitelist: Optional[HubWhitelistPublication] = None


class PlaceNodeOnHubUsecase:
    """대장의 노드 한 대를 허브 밑에 배치하고, 커밋 뒤 항상 발행한다."""

    def __init__(
        self,
        hub_repository: HubRepository,
        hub_whitelist_service: HubWhitelistService,
        node_placement_service: NodePlacementService,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.hub_repository = hub_repository
        self.hub_whitelist_service = hub_whitelist_service
        self.node_placement_service = node_placement_service
        self.clock = clock

    async def execute(
        self, *, actor_member_id: str, store_id: UUID, hub_id: UUID, mac_address: str
    ) -> PlaceNodeOnHubResult:
        """대장의 `mac_address` 를 그 허브 밑에 배치한다.

        1. 매장 경계 — 그 허브가 그 매장 것인가.
        2. 한도 — `HubWhitelistService.limit_of` 가 마지막 보고에서 잰다(없으면 12).
        3. 원자 배치 — 판정은 `NodePlacementService.attach` 가 한다. 이동도 여기서 일어난다.
        4. 커밋 뒤 항상 발행 — 이동이었으면 옛 허브에도.
        5. 감사.
        6. 화면 모양으로 옮긴다.

        Args:
            actor_member_id: 배치를 시킨 사람. 감사에 실린다. 세션 자체가 아니라
                식별자만 받는다 — 라우터가 세션에서 풀어 넘긴다.

        Raises:
            AppException: HUB_NOT_FOUND(404), 그 밖은 `NodePlacementService.attach` 가 던진 것.
        """
        # 1 매장 경계
        hub = self.hub_repository.find(store_id=store_id, hub_id=hub_id)
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

        # 2 한도
        limit = self.hub_whitelist_service.limit_of(hub.id)

        # 3 원자 배치
        now = self.clock()
        outcome = self.node_placement_service.attach(
            store_id=store_id, hub_id=hub.id, mac_address=mac_address, limit=limit, now=now
        )
        node = outcome.node

        # 4 커밋 뒤 항상 발행 — 이미 커밋됐으니 한도 초과는 예외 대신 published=False 로.
        #   `now` 를 재사용하지 않고 발행 직전에 시계를 다시 읽는다 — `attach` 가 허브
        #   락을 기다리는 동안 다른 발행이 먼저 커밋해 더 높은 revision 을 쓰면, 그새
        #   낡아진 `now` 로 여기서 발행할 값이 그 revision 보다 낮아져 허브가 stale 로
        #   버린다(`build_publish` 의 "발행하는 순간"). 옛 허브 발행도 같은 이유로
        #   따로 다시 읽는다 — `unplace` 와 같은 방식.
        whitelist = await self.hub_whitelist_service.publish(hub=hub, now=self.clock(), after_commit=True)

        moved_from_whitelist: Optional[HubWhitelistPublication] = None
        moved_from_hub_mac: Optional[str] = None
        if outcome.moved_from_hub_id is not None:
            # 옛 허브는 매장에서 떨어져 있을 수 있어 매장 조건 없이 찾는다.
            old_hub = self.hub_repository.find(store_id=ANY_STORE, hub_id=outcome.moved_from_hub_id)
            if old_hub is not None:
                moved_from_hub_mac = old_hub.mac_address
                moved_from_whitelist = await self.hub_whitelist_service.publish(
                    hub=old_hub, now=self.clock(), after_commit=True
                )
            else:
                # 옛 허브 자체를 못 찾았다 — 발행 시도조차 못 한다. `skip_publish` 가
                # `publish` 의 한도 초과 갈래와 같은 모양으로 접고 로그를 남긴다.
                moved_from_whitelist = self.hub_whitelist_service.skip_publish(
                    hub_id=outcome.moved_from_hub_id,
                    hub_mac=None,
                    now=self.clock(),
                    reason="OLD_HUB_NOT_FOUND",
                )

        # 5 감사 — sync 와 같은 발행 필드(store_id·hub_mac·revision·published)를 싣는다.
        #   이동이었으면 옛 허브 쪽 같은 필드도 `moved_from_` 접두로 함께 싣는다.
        emit_node_placement_audit(
            event="node_placed_on_hub",
            message="노드를 허브에 배치",
            actor_member_id=actor_member_id,
            hub_id=hub.id,
            node_id=node.id,
            mac_address=node.mac_address,
            store_id=str(store_id),
            hub_mac=hub.mac_address,
            revision=whitelist.revision,
            published=whitelist.published,
            moved_from_hub_id=(
                str(outcome.moved_from_hub_id) if outcome.moved_from_hub_id is not None else None
            ),
            moved_from_hub_mac=moved_from_hub_mac,
            moved_from_revision=(moved_from_whitelist.revision if moved_from_whitelist is not None else None),
            moved_from_published=(
                moved_from_whitelist.published if moved_from_whitelist is not None else None
            ),
        )

        # 6 화면 모양
        return PlaceNodeOnHubResult(
            node=NodeDetailResult.of(node),
            whitelist=whitelist,
            moved_from_hub_id=outcome.moved_from_hub_id,
            moved_from_whitelist=moved_from_whitelist,
        )
